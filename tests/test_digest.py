from mailbridge import mail, server
from email.message import EmailMessage
import pytest


def test_disable_reply(monkeypatch):
    monkeypatch.setenv("ALLOW_REPLY", "false")
    monkeypatch.setattr(
        mail, "fetch_message", lambda _: pytest.fail("unexpected network")
    )
    with pytest.raises(ValueError, match="disabled"):
        server.draft_reply("fake", "message")


def test_html_and_headers():
    msg = EmailMessage()
    msg.set_content(
        "<p>Invoice &amp; balance</p><script>bad()</script>", subtype="html"
    )
    assert mail.message_details(msg)["body_text"].strip() == "Invoice & balance"
    from unittest.mock import MagicMock

    client = MagicMock()
    client.uid.return_value = (
        "OK",
        [
            (
                b"1 (FLAGS (\\Answered \\Flagged)",
                b"List-ID: hello\r\nMessage-ID: <id@a.com>\r\n\r\n",
            )
        ],
    )
    row = mail.headers_for(client, "INBOX", "2", "1")
    assert (
        row["answered"]
        and row["starred"]
        and row["newsletter"]
        and row["internet_id"] == "<id@a.com>"
    )


def test_local_summary(monkeypatch, tmp_path):
    from mailbridge import digest
    import json

    monkeypatch.setattr(
        server,
        "mailbox_digest",
        lambda **kwargs: {"items": [], "counts": {"newsletter": 0}},
    )
    target = tmp_path / "latest.json"
    digest.save(target)
    assert json.loads(target.read_text())["counts"]["newsletter"] == 0
    assert target.stat().st_mode & 0o077 == 0


def test_digest(monkeypatch):
    def headers(client, folder, validity, uid):
        return dict(
            message_id=uid,
            subject="Invoice: urgent",
            seen=False,
            **{
                "from": "Sales <sales@example.org>",
                "internet_id": "<same@example.org>",
                "answered": False,
                "newsletter": True,
                "starred": False,
            },
        )

    from unittest.mock import MagicMock

    client = MagicMock()
    monkeypatch.setattr(mail, "open_imap", lambda: client)
    monkeypatch.setattr(mail, "select", lambda c, f: "42")
    monkeypatch.setattr(mail, "search_uids", lambda c, q: ["1", "2"])
    monkeypatch.setattr(mail, "headers_for", headers)
    rules = [{"sender": "sales@example.org", "folder": "Bills"}]
    result = server.mailbox_digest(rules=rules)
    assert result["counts"] == dict(
        newsletter=2,
        financial=2,
        important=2,
        possibly_unanswered=2,
        possible_duplicate=1,
    )
    assert result["items"][0]["suggested_folder"] == "Bills"
    assert client.uid.call_count == 0
    with pytest.raises(ValueError):
        server.mailbox_digest(rules=[{"sender": "*", "folder": "bad\n"}])
