import pytest
from email.message import EmailMessage
from mailbridge import outgoing as out, native, store, server, reading


@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setenv("AUDIT_DB", str(tmp_path / "draft.db"))
    monkeypatch.setenv("MAIL_ADDRESS", "user@example.invalid")
    monkeypatch.setenv("DRAFT_STORAGE", "native")
    for flag in ["COMPOSE", "REPLY", "FORWARD", "SAVE_DRAFTS"]:
        monkeypatch.setenv("ALLOW_" + flag, "true")
    monkeypatch.setenv("ALLOW_DIRECT_SEND", "false")
    msg = EmailMessage()
    msg["From"] = "a@example.org"
    msg["To"] = "user@example.invalid"
    msg["Subject"] = "Demo"
    msg["Message-ID"] = "<demo@example.org>"
    msg.set_content("original <script>")
    monkeypatch.setattr(reading, "body_message", lambda _: msg)
    monkeypatch.setattr(
        native, "auto_save", lambda _: pytest.fail("unexpected mailbox save")
    )


TO = ["a@example.org"]
HTML = '<h2 style="color: #225588; font-size: 20px">Résumé</h2><table><tr><td colspan="2">A &amp; B</td></tr></table><p>See <a href="https://example.org">site</a></p>'


def test_rich():
    clean = out._clean(HTML)
    for text in [
        "<h2",
        "color",
        "20px",
        "<table>",
        'colspan="2"',
        "https://example.org",
    ]:
        assert text in clean
    draft = out.draft_message(TO, "Test", html=HTML, stage_only=True)
    assert (
        "Résumé" in draft["body"]
        and "A & B" in draft["body"]
        and "https://example.org" in draft["body"]
    )
    edited = out.update_draft(draft["draft_id"], html="<p>Revised</p>")
    assert edited["body"] == "Revised" and edited["revision"] == 1
    assert not out.update_draft(draft["draft_id"], body="Plain", html="")["html"]


@pytest.mark.parametrize(
    "attack",
    [
        "<script>alert(1)</script>",
        '<a href="javascript:alert(1)">x</a>',
        '<a href="//evil.example">x</a>',
        '<img src="https://evil.example/x">',
        '<p onclick="alert(1)" style="color:red;background:url(https://evil.example);position:fixed;display:none">x</p>',
        '<svg onload="alert(1)"></svg>',
        '<div style="color:expression(alert(1))">x</div>',
    ],
)
def test_unsafe(attack):
    clean = out._clean("<p>Safe</p>" + attack)
    assert all(
        s not in clean
        for s in [
            "alert",
            "evil",
            "onclick",
            "position",
            "display",
            "<svg",
            "script",
            "expression",
        ]
    )


@pytest.mark.parametrize("fn", [server.draft_reply, out.draft_reply_all])
def test_reply(fn, monkeypatch):
    row = fn("opaque", html=HTML, stage_only=True)
    assert row["in_reply_to"] == "<demo@example.org>" and "<table>" in row["html"]
    with pytest.raises(ValueError):
        out.update_draft(row["draft_id"], to=["different@example.org"])
    monkeypatch.setenv("ALLOW_REPLY", "false")
    with pytest.raises(ValueError):
        fn("opaque", html=HTML, stage_only=True)


def test_forward():
    row = out.draft_forward("opaque", TO, html=HTML, stage_only=True)
    assert "original &lt;script&gt;" in row["html"]
    edited = out.update_draft(row["draft_id"], html="<b>New</b>")
    assert (
        edited["html"].count("original") == 1
        and edited["body"].startswith("New")
        and edited["body"].count("original") == 1
    )
    with pytest.raises(ValueError):
        out.update_draft(row["draft_id"], body="Different")


def test_inline(monkeypatch):
    import base64

    image = {
        "filename": "logo.png",
        "mime": "image/png",
        "inline_id": "logo",
        "data_base64": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
    }
    rich = '<p>Team</p><img src="cid:logo" alt="Logo" width="80">'

    def stage(items):
        return out.draft_message(
            TO, "Logo", html=rich, attachments=items, stage_only=True
        )

    with pytest.raises(ValueError, match="ALLOW_SEND_ATTACHMENTS"):
        stage([image])
    monkeypatch.setenv("ALLOW_SEND_ATTACHMENTS", "true")
    for items in [
        [],
        [image, image],
        [dict(image, mime="image/svg+xml")],
        [dict(image, data_base64="YWJj")],
    ]:
        with pytest.raises(ValueError):
            stage(items)
    row = stage([image])
    key = row["draft_id"]
    assert "data_base64" not in row["attachments"][0]
    msg, raw = native._wire(store.get_draft(key, include_data=True))
    parsed = native._parse(raw)
    assert "cid:logo" in parsed.get_body(("html",)).get_content()
    part = next(p for p in parsed.walk() if p.get_content_type() == "image/png")
    assert part["Content-ID"] == "<logo>" and part.get_content_disposition() == "inline"
    assert part.get_payload(decode=True) == base64.b64decode(image["data_base64"])
    with pytest.raises(ValueError):
        out.update_draft(key, attachments=[])
    monkeypatch.setenv("ALLOW_SEND_ATTACHMENTS", "false")
    with pytest.raises(ValueError):
        out.update_draft(key, html=rich)


def test_preserve_forward_requires_read(monkeypatch):
    msg = reading.body_message("x")
    msg.add_alternative(
        '<table><tr><td>Cost</td></tr></table><img src="https://tracker.invalid/t"><script>bad()</script>',
        subtype="html",
    )

    def forward():
        return out.draft_forward(
            "x", TO, html="<p>FYI</p>", preserve_formatting=True, stage_only=True
        )

    monkeypatch.setenv("ALLOW_HTML_READ", "false")
    with pytest.raises(ValueError, match="ALLOW_HTML_READ"):
        forward()
    monkeypatch.setenv("ALLOW_HTML_READ", "true")
    row = forward()
    assert "original" in row["body"]
    edited = out.update_draft(row["draft_id"], html="<p>Updated</p>")
    assert (
        "<table>" in edited["html"]
        and "tracker" not in edited["html"]
        and "bad()" not in edited["html"]
    )
    assert "FYI" not in edited["html"] and "Updated" in edited["html"]


def test_mcp_edit():
    import asyncio

    async def run():
        tools = {x.name: x for x in await server.mcp.list_tools()}
        for name in (
            "draft_message",
            "draft_reply",
            "draft_reply_all",
            "draft_forward",
        ):
            assert {"stage_only", "html"} <= tools[name].inputSchema[
                "properties"
            ].keys()
        import json

        def unpack(result):
            return (
                result[1] if isinstance(result, tuple) else json.loads(result[0].text)
            )

        row = await server.mcp.call_tool(
            "draft_message",
            {"to": TO, "subject": "Example", "html": HTML, "stage_only": True},
        )
        row = unpack(row)
        updated = await server.mcp.call_tool(
            "update_draft", {"draft_id": row["draft_id"], "html": "<h2>Revised</h2>"}
        )
        updated = unpack(updated)
        assert updated["body"] == "Revised" and updated["html"] == "<h2>Revised</h2>"
        assert not server.get_capabilities()["send"]

    asyncio.run(run())


def test_message_id_does_not_reveal_computer_name(monkeypatch):
    import socket

    monkeypatch.setattr(socket, "getfqdn", lambda *a: "private-laptop.internal")
    row = out.draft_message(TO, "Hi", "text", stage_only=True)
    _, raw = native._wire(store.get_draft(row["draft_id"], include_data=True))
    assert b"private-laptop" not in raw
    assert native._parse(raw)["Message-ID"].endswith("@example.invalid>")


@pytest.mark.parametrize(
    "body", ["<html><body><h1>Hi</h1></body></html>", " <!DOCTYPE html><p>Hi</p>", "<h2>Hi</h2><p>x</p>\n"]
)
def test_markup_in_plain_body_is_redirected(body):
    with pytest.raises(ValueError, match="html input"):
        out.draft_message(TO, "Hi", body, stage_only=True)
    row = out.draft_message(TO, "Hi", "Use <b> for bold, 3 < 5", stage_only=True)
    with pytest.raises(ValueError, match="html input"):
        out.update_draft(row["draft_id"], body=body)
