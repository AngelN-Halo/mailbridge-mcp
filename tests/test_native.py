import pytest
from unittest.mock import MagicMock
from mailbridge import mail, outgoing, reading, server, store


@pytest.fixture
def box(monkeypatch, tmp_path):
    for k, v in dict(
        MAIL_ADDRESS="test@example.invalid",
        AUDIT_DB=str(tmp_path / "state.db"),
        ALLOW_SAVE_DRAFTS="true",
        ALLOW_FORWARD="true",
        ALLOW_SEND_ATTACHMENTS="true",
        ALLOW_DIRECT_SEND="false",
    ).items():
        monkeypatch.setenv(k, v)
    client = MagicMock()
    monkeypatch.setattr(mail, "open_imap", lambda: client)
    client.list.return_value = ("OK", [rb'() "/" Drafts', rb'(\Drafts) "/" Draft'])
    client.select.return_value = ("OK", [b"1"])
    client.response.side_effect = lambda k: (
        k,
        [b"83 4" if k == "APPENDUID" else b"83"],
    )
    client.append.return_value = ("OK", [b"yes"])
    client.uid.side_effect = lambda *a: (
        "OK",
        [
            (
                b"1 (UID 4 FLAGS (\\Draft \\Seen) BODY[]",
                client.append.call_args.args[-1],
            ),
            b")",
        ],
    )
    return client


@pytest.mark.parametrize("recover", [True, False])
def test_yahoo_readback(box, recover):
    from mailbridge import native

    key = store.create_draft("to@example.invalid", "test", "body", "", "")

    def read(cmd, *args):
        if cmd.upper() == "SEARCH":
            return "OK", [b"4"]
        return "OK", [
            (
                rb"1 (UID 4 FLAGS (\Seen) BODY[]",
                b"References: <thread@example.invalid>\r\n"
                + box.append.call_args.args[-1],
            ),
            b")",
        ]

    box.uid.side_effect = read
    if recover:
        box.append.side_effect = TimeoutError
        with pytest.raises(RuntimeError):
            native.save_native_draft(key)
        result = native.reconcile(key)
    else:
        result = native.save_native_draft(key)
    assert result["state"] == "native_saved" and box.append.call_count == 1


def test_export(box):
    from mailbridge import native

    row = outgoing._create(
        "forward",
        ["to@example.invalid"],
        "Forward",
        "hello",
        None,
        None,
        None,
        attachments=[
            dict(filename="sample.MP3", mime="audio/mpeg", data_base64="SUQz")
        ],
    )
    result = native.save_native_draft(row["draft_id"])
    assert result["state"] == "native_saved" and result["message_id"] == mail.encode_id(
        "Draft", "83", "4"
    )
    folder, flags, _, raw = box.append.call_args.args
    assert folder == '"Draft"' and "\\Draft" in flags and b"sample.MP3" in raw
    assert (
        native.save_native_draft(row["draft_id"]) == result
        and box.append.call_count == 1
    )
    assert "BODY.PEEK" in box.uid.call_args.args[-1]
    with pytest.raises(ValueError):
        store.decide(row["draft_id"], "approved", "tester")


def test_mismatch(box):
    from mailbridge import native

    key = store.create_draft("to@example.invalid", "subject", "body", "", "")
    box.uid.side_effect = lambda *args: (
        "OK",
        [(rb"1 (FLAGS (\Draft)", b"To: wrong@example.invalid\r\n\r\nbody")],
    )
    with pytest.raises(RuntimeError):
        native.save_native_draft(key)
    assert store.get_draft(key)["state"] == "native_unknown"


def test_unknown_does_not_repeat(box):
    from mailbridge import native

    key = store.create_draft("to@example.invalid", "test", "body", "", "")
    box.append.side_effect = TimeoutError
    with pytest.raises(RuntimeError, match="Do not retry"):
        native.save_native_draft(key)
    with pytest.raises(ValueError):
        native.save_native_draft(key)
    assert (
        box.append.call_count == 1 and store.get_draft(key)["state"] == "native_unknown"
    )


def test_no_guess(box, monkeypatch):
    from mailbridge import native

    key = store.create_draft("to@example.invalid", "test", "body", "", "")
    monkeypatch.setenv("ALLOW_SAVE_DRAFTS", "false")
    with pytest.raises(ValueError, match="ALLOW_SAVE"):
        native.save_native_draft(key)
    monkeypatch.setenv("ALLOW_SAVE_DRAFTS", "true")
    box.list.return_value = ("OK", [b'() "/" Drafts'])
    with pytest.raises(ValueError, match="uniquely"):
        native.save_native_draft(key)
    box.append.assert_not_called()


def test_native_reply_and_no_smtp(box, monkeypatch):
    monkeypatch.setenv("DRAFT_STORAGE", "yahoo")
    from email.message import EmailMessage

    m = EmailMessage()
    m["From"] = "reply@example.invalid"
    m["Subject"] = "Hello"
    m.set_content("test")
    monkeypatch.setattr(mail, "fetch_message", lambda _: m)
    assert server.draft_reply("id", "thanks")["state"] == "native_saved"
    assert (
        outgoing.draft_forward("id", ["to@example.invalid"])["state"] == "native_saved"
    )
    key = store.create_draft("test@example.invalid", "subject", "body", "", "")
    store.decide(key, "approved", "test")
    monkeypatch.setattr(mail, "smtp_send", lambda _: pytest.fail("unexpected SMTP"))
    for call in (server.send_reply, outgoing.send_draft):
        with pytest.raises(ValueError, match="your mail app"):
            call(key)
    assert store.get_draft(key)["state"] == "approved"


def test_read_native(box, monkeypatch):
    from mailbridge import native

    monkeypatch.setattr(mail, "find_messages", lambda folder, limit: {"folder": folder})
    assert native.list_native_drafts()["folder"] == "Draft"
    with pytest.raises(ValueError):
        native.get_native_draft(mail.encode_id("INBOX", "1", "2"))
    from email.message import EmailMessage

    msg = EmailMessage()
    msg.set_content("test")
    monkeypatch.setattr(reading, "body_message", lambda _: msg)
    assert (
        native.get_native_draft(mail.encode_id("Draft", "1", "2"))["body_text"].strip()
        == "test"
    )
