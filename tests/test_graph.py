"""A fake Microsoft. No real account, credentials or network."""

import base64
import json
import sys
from pathlib import Path
from urllib.parse import unquote

import httpx
import pytest
from mailbridge import (
    control,
    graph,
    mail,
    native,
    outgoing,
    providers,
    reading,
    server,
    setup,
)

ADDRESS = "fixture@example.org"
CLIENT = "11111111-2222-3333-4444-555555555555"
FIRST, SECOND, DRAFT = "message-one=", "message-two=", "draft-item-1="


def person(name, address):
    return {"emailAddress": {"name": name, "address": address}}


def item(mid, subject, day, **extra):
    return {
        "id": mid,
        "internetMessageId": f"<{mid.strip('=')}@example.org>",
        "from": person("Zoë Ortiz", "zoe@example.org"),
        "toRecipients": [person("Fixture", ADDRESS)],
        "subject": subject,
        "sentDateTime": f"2026-12-{day:02}T10:00:00Z",
        "receivedDateTime": f"2026-12-{day:02}T10:00:05Z",
        "isRead": False,
        "flag": {"flagStatus": "notFlagged"},
        "importance": "normal",
        "hasAttachments": False,
        "conversationId": "conv'1",
        "parentFolderId": "f-inbox",
        "isDraft": False,
        "body": {
            "contentType": "html",
            "content": "<p>Hello <b>there</b></p><script>x()</script>",
        },
        "internetMessageHeaders": [{"name": "References", "value": "<a@example.org>"}],
        **extra,
    }


class Fake:
    def __init__(self):
        self.seen = []
        self.valid = {"refresh-0"}
        self.used = []
        self.pending = 1
        self.who = ADDRESS
        self.override = None
        self.write = False
        self.reply = None
        self.change = lambda item: item
        self.messages = [
            item(SECOND, "Budget", 20, isRead=True, hasAttachments=True),
            item(FIRST, "Hello", 10, flag={"flagStatus": "flagged"}),
        ]
        self.files = [
            {
                "id": "file-1=",
                "name": "../n\u0151te.txt",
                "contentType": "text/plain",
                "size": 5,
                "isInline": False,
                "@odata.type": "#microsoft.graph.fileAttachment",
            },
            {
                "id": "link-1=",
                "name": "cloud",
                "contentType": None,
                "size": 9,
                "isInline": False,
                "@odata.type": "#microsoft.graph.referenceAttachment",
            },
        ]

    def __call__(self, request):
        url = request.url
        path = unquote(url.raw_path.decode().split("?")[0])
        self.seen.append((request.method, url.host, path, dict(url.params)))
        if url.host == "login.microsoftonline.com":
            return self.login(path, dict(httpx.QueryParams(request.content.decode())))
        assert url.host == "graph.microsoft.com"
        if request.method == "POST":
            return self.save(path, request)
        assert request.method == "GET"
        assert "ImmutableId" in request.headers["Prefer"]
        if self.override:
            reply, self.override = self.override, None
            return reply
        assert request.headers["Authorization"].startswith("Bearer access-")
        return self.mail(path.removeprefix("/v1.0/me/"), dict(url.params))

    def save(self, path, request):
        """What Outlook does with an uploaded draft, close enough to test against."""
        import email
        import email.policy

        assert self.write and path == "/v1.0/me/messages"
        assert request.headers["Content-Type"] == "text/plain"
        if self.reply:
            if isinstance(self.reply, Exception):
                raise self.reply
            return self.reply
        raw = base64.b64decode(request.content, validate=True)
        msg = email.message_from_bytes(raw, policy=email.policy.default)

        def who(key):
            return [
                person(a.display_name, a.addr_spec)
                for h in msg.get_all(key, [])
                for a in h.addresses
            ]

        rich = msg.get_body(("html",))
        text = (rich or msg.get_body(("plain",))).get_content()
        if rich:
            text = (
                f"<html><head><style>p {{x}}</style></head><body>{text}</body></html>"
            )
        files = [p for p in msg.walk() if p.get_filename()]
        self.files = [
            {
                "id": f"saved-{i}=",
                "name": p.get_filename(),
                "contentType": p.get_content_type(),
                "size": 1,
                "isInline": False,
                "data": p.get_payload(decode=True),
            }
            for i, p in enumerate(files)
        ]
        saved = item(
            f"saved-draft-{len(self.messages)}=",
            str(msg["Subject"]),
            30,
            isDraft=True,
            toRecipients=who("To"),
            ccRecipients=who("Cc"),
            bccRecipients=who("Bcc"),
            hasAttachments=bool(files),
            body={"contentType": "html" if rich else "text", "content": text},
        )
        saved["replyHeader"] = str(msg["In-Reply-To"] or "")
        self.messages.insert(0, self.change(saved))
        return httpx.Response(201, json=dict(id=saved["id"]))

    def login(self, path, form):
        assert path.startswith("/example.org/") and form["client_id"] == CLIENT
        scope = form.get("scope", "Mail.Read")
        assert "Mail.Read" in scope and "Send" not in scope
        assert "Write" not in scope or self.write
        if path.endswith("devicecode"):
            return httpx.Response(
                200,
                json=dict(
                    device_code="dev-secret",
                    user_code="ABCD",
                    verification_uri="https://microsoft.com/devicelogin",
                    expires_in=900,
                    interval=1,
                ),
            )
        if "device_code" in form:
            if self.pending:
                self.pending -= 1
                return httpx.Response(400, json=dict(error="authorization_pending"))
            part = (
                base64.urlsafe_b64encode(
                    json.dumps(dict(preferred_username=self.who)).encode()
                )
                .decode()
                .rstrip("=")
            )
            return httpx.Response(
                200,
                json=dict(
                    access_token="access-x",
                    refresh_token="refresh-0",
                    id_token=f"h.{part}.s",
                ),
            )
        self.used.append(form["refresh_token"])
        if form["refresh_token"] not in self.valid:
            return httpx.Response(
                400,
                json=dict(
                    error="invalid_grant",
                    error_description="AADSTS700082 secret detail",
                ),
            )
        new = f"refresh-{len(self.used)}"
        self.valid.add(new)
        return httpx.Response(
            200,
            json=dict(
                access_token=f"access-{len(self.used)}",
                refresh_token=new,
                expires_in=3600,
            ),
        )

    def mail(self, path, q):
        ok = lambda data: httpx.Response(200, json=data)
        if path == "mailFolders":
            return ok(
                dict(
                    value=[
                        dict(id="f-inbox", displayName="Inbox", childFolderCount=1),
                        dict(id="f-drafts", displayName="Entwürfe", childFolderCount=0),
                    ]
                )
            )
        if path == "mailFolders/f-inbox/childFolders":
            return ok(
                dict(value=[dict(id="f-work", displayName="Work", childFolderCount=0)])
            )
        if path in ("mailFolders/drafts", "mailFolders/inbox"):
            return ok(dict(id="f-drafts", totalItemCount=2, unreadItemCount=1))
        if path.startswith("mailFolders/") and path.endswith("/messages"):
            return ok({"value": self.messages, "@odata.count": 7})
        if path.startswith("mailFolders/"):
            return httpx.Response(404, json={})
        mid, _, rest = path.removeprefix("messages/").partition("/")
        if rest == "attachments":
            return ok(
                dict(
                    value=[
                        {k: v for k, v in f.items() if k != "data"} for f in self.files
                    ]
                )
            )
        if rest.endswith("$value"):
            fid = rest.split("/")[1]
            data = next(f.get("data", b"hello") for f in self.files if f["id"] == fid)
            return httpx.Response(200, content=data)
        if mid == DRAFT:
            return ok(item(DRAFT, "Draft", 5, isDraft=True))
        return ok(next(m for m in self.messages if m["id"] == mid))


@pytest.fixture
def fake(monkeypatch):
    f = Fake()
    monkeypatch.setattr(
        graph, "_http", lambda: httpx.Client(transport=httpx.MockTransport(f))
    )
    monkeypatch.setattr(graph.time, "sleep", lambda s: None)
    monkeypatch.setattr(graph, "_access", {})
    return f


@pytest.fixture
def box(fake, tmp_path, monkeypatch):
    p = tmp_path / "profile"
    setup.create(
        p,
        ADDRESS,
        "refresh-0",
        48121,
        {"ALLOW_HTML_READ", "ALLOW_ATTACHMENT_READ"},
        provider="microsoft",
        client_id=CLIENT,
        tenant="example.org",
    )
    for k, v in setup.profile(p).items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("AUDIT_DB", str(p / "desktop.db"))
    fake.profile = p
    return fake


def test_sign_in(fake):
    said = []
    value = graph.sign_in(
        ADDRESS.upper(), CLIENT, "example.org", said.append, lambda s: None
    )
    assert value == "refresh-0" and "ABCD" in said[0] and "dev-secret" not in str(said)


def test_wrong_account_is_refused(fake):
    fake.who = "someone@example.org"
    with pytest.raises(graph.SignInProblem, match="different account"):
        graph.sign_in(ADDRESS, CLIENT, "example.org", lambda s: None, lambda s: None)


def test_errors_are_plain_and_hide_details():
    text = graph._explain(
        dict(error="x", error_description="AADSTS7000218: trace secret-id")
    )
    assert "public client" in text and "secret-id" not in text
    assert "secret" not in graph._explain(
        dict(error="x", error_description="AADSTS1 secret")
    )


def test_wizard(fake, tmp_path, monkeypatch, capsys):
    p = tmp_path / "new"
    monkeypatch.setattr(sys, "argv", ["x", "desktop", "--profile", str(p)])
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    answers = iter(["6", ADDRESS, CLIENT, "n", "y", "y"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    control.main()
    data = setup.profile(p)
    assert data["MS_TENANT"] == "example.org" and data["MAIL_READ_ONLY"] == "true"
    assert "refresh-0" not in capsys.readouterr().out + (p / ".env").read_text()
    fake.who, fake.pending = "other@example.org", 0
    before = (p / ".env").read_bytes()
    monkeypatch.setattr(sys, "argv", ["x", "sign-in", "--profile", str(p)])
    with pytest.raises(SystemExit):
        control.main()
    assert "different account" in capsys.readouterr().err
    assert (p / ".env").read_bytes() == before


def test_renewed_sign_in_is_saved_encrypted(box):
    server.list_messages()
    server.list_messages()
    assert box.used == ["refresh-0"]
    state = box.profile / "microsoft-signin.json"
    assert "refresh" not in state.read_text() and state.stat().st_mode & 0o077 == 0
    graph._access.clear()
    server.list_messages()
    assert box.used[-1] == "refresh-1"


def test_falls_back_then_asks_to_sign_in(box):
    server.list_messages()
    graph._access.clear()
    box.valid = {"refresh-0"}
    server.list_messages()
    assert box.used[-2:] == ["refresh-1", "refresh-0"]
    graph._access.clear()
    box.valid = set()
    with pytest.raises(ValueError, match="sign-in") as caught:
        server.list_messages()
    assert "secret detail" not in str(caught.value)


def test_signing_in_again_replaces_renewed_copy(box, monkeypatch):
    server.list_messages()
    setup.replace_secret(box.profile, "refresh-new")
    box.valid = {"refresh-new"}
    monkeypatch.setenv("MAIL_SECRET", setup.profile(box.profile)["MAIL_SECRET"])
    server.list_messages()
    assert box.used[-1] == "refresh-new"


def test_expired_access_is_renewed_once(box):
    server.list_messages()
    box.override = httpx.Response(401, json={})
    assert server.list_messages()["messages"]
    assert len(box.used) == 2


def test_waits_once_when_busy(box):
    box.override = httpx.Response(429, headers={"Retry-After": "3"}, json={})
    assert server.list_messages()["messages"]


def test_listing(box):
    result = server.list_messages(limit=1, unread_only=True)
    assert result["total_matches"] == 7 and result["truncated"]
    row = result["messages"][0]
    assert row["from"] == "Zoë Ortiz <zoe@example.org>" and row["seen"] is True
    q = box.seen[-1][3]
    assert (
        q["$filter"] == "receivedDateTime ge 1900-01-01T00:00:00Z and isRead eq false"
    )


def test_search_words_cannot_add_operators(box):
    result = server.search_messages('from:boss" OR (x) -hello', unread_only=True)
    assert box.seen[-1][3]["$search"] == '"from AND boss AND or AND x AND hello"'
    assert [m["message_id"] for m in result["messages"]] == [FIRST]
    with pytest.raises(ValueError, match="word"):
        server.search_messages('"()"')


def test_advanced_search(box):
    result = reading.search_messages_advanced(
        sender="zoe@example.org", since="2026-12-15", has_attachment=True
    )
    assert (
        box.seen[-1][3]["$search"] == '"from:zoe@example.org AND received>=2026-12-14"'
    )
    assert [m["message_id"] for m in result["messages"]] == [SECOND]
    reading.search_messages_advanced(since="2026-12-15", flagged_only=True)
    assert (
        box.seen[-1][3]["$filter"]
        == "receivedDateTime ge 2026-12-15T00:00:00Z and flag/flagStatus eq 'flagged'"
    )


def test_folders(box):
    names = {f["name"]: f["flags"] for f in reading.list_folders()["folders"]}
    assert names == {"Inbox": [], "Entwürfe": ["\\Drafts"], "Inbox/Work": []}
    server.list_messages("inbox/work")
    assert box.seen[-1][2].endswith("/mailFolders/f-work/messages")
    assert reading.get_folder_stats("INBOX")["unseen"] == 1
    with pytest.raises(ValueError, match="list_folders"):
        server.list_messages("Missing")


def test_message_and_html(box):
    details = server.get_message(SECOND)
    assert details["body_text"].split() == ["Hello", "there"]
    assert details["subject"] == "Budget" and "nőte.txt" in details["attachments"][0]
    text = reading.get_message_html(SECOND)["html"]
    assert "<b>there</b>" in text and "script" not in text
    with pytest.raises(ValueError, match="message_id"):
        server.get_message("../../users/other")


def test_attachments(box):
    listed = reading.list_attachments(SECOND)["attachments"]
    assert listed[0]["filename"] == "nőte.txt"
    assert reading.extract_attachment_text(SECOND, "file-1=")["text"].strip() == "hello"
    with pytest.raises(ValueError, match="cloud"):
        reading.attachment(SECOND, "link-1=")
    with pytest.raises(ValueError, match="size"):
        graph.attachment(SECOND, "file-1=", 3)


def test_thread_is_oldest_first(box):
    result = reading.get_thread(SECOND)
    assert [m["message_id"] for m in result["messages"]] == [FIRST, SECOND]
    assert box.seen[-1][3]["$filter"] == "conversationId eq 'conv''1'"


def test_drafts_are_checked(box):
    assert native.list_native_drafts()["messages"]
    assert native.get_native_draft(DRAFT)["subject"] == "Draft"
    with pytest.raises(ValueError, match="Drafts"):
        native.get_native_draft(FIRST)


def test_digest(box):
    report = server.mailbox_digest()
    assert report["counts"]["possibly_unanswered"] == 0 and len(report["items"]) == 2


def test_next_page_must_stay_with_microsoft(box):
    box.override = httpx.Response(
        200, json={"value": [], "@odata.nextLink": "https://evil.example.org/"}
    )
    with pytest.raises(ValueError, match="Unexpected"):
        graph._folders()


def test_only_reading_and_drafts_are_possible(box, tmp_path):
    with pytest.raises(ValueError, match="Microsoft"):
        mail.open_imap()
    for grant in ("ALLOW_MOVE", "ALLOW_MARK_READ", "ALLOW_STAR", "ALLOW_TRASH"):
        with pytest.raises(ValueError):
            setup.configure(box.profile, {grant})
    server.list_messages()
    assert {m for m, host, *_ in box.seen if host == "graph.microsoft.com"} == {"GET"}


def test_drafts_need_permission(box):
    with pytest.raises(ValueError, match="ALLOW_COMPOSE"):
        outgoing.draft_message(["a@example.org"], "Hi", "text")
    assert not [s for s in box.seen if s[0] == "POST" and s[1] == "graph.microsoft.com"]


@pytest.fixture
def drafts(box, monkeypatch):
    setup.configure(box.profile, setup.PRESETS["assistant"])
    for k, v in setup.profile(box.profile).items():
        monkeypatch.setenv(k, v)
    box.write = True
    box.saves = lambda: [
        s for s in box.seen if s[0] == "POST" and s[1] == "graph.microsoft.com"
    ]
    return box


PNG = base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode()


def test_formatted_draft_with_files(drafts):
    result = outgoing.draft_message(
        ["a@example.org"],
        "Zoë’s plan",
        cc=["c@example.org"],
        bcc=["b@example.org"],
        html="<h1 style='color:#165c52'>Plan &amp; notes</h1><img src='cid:logo' alt='Logo'>",
        attachments=[
            dict(
                filename="logo.png", mime="image/png", data_base64=PNG, inline_id="logo"
            ),
            dict(filename="a.txt", mime="text/plain", data_base64="aGk="),
        ],
    )
    assert result["state"] == "native_saved" and len(drafts.saves()) == 1
    saved = native.get_native_draft(result["message_id"])
    assert saved["subject"] == "Zoë’s plan" and "b@example.org" in saved["bcc"]
    again = native.save_native_draft(result["draft_id"])
    assert again["message_id"] == result["message_id"] and len(drafts.saves()) == 1


def test_replies_and_forwards(drafts):
    server.draft_reply(FIRST, html="<p>Thanks</p>")
    saved = drafts.messages[0]
    assert (
        saved["subject"] == "Re: Hello"
        and saved["replyHeader"] == "<message-one@example.org>"
    )
    assert saved["toRecipients"][0]["emailAddress"]["address"] == "zoe@example.org"
    outgoing.draft_forward(
        FIRST, ["a@example.org"], html="<p>See this</p>", preserve_formatting=True
    )
    assert "there" in drafts.messages[0]["body"]["content"]
    assert len(drafts.saves()) == 2


@pytest.mark.parametrize(
    "code,words", [(403, "Mail.ReadWrite"), (429, "few minutes"), (401, "sign-in")]
)
def test_refused_draft_can_be_tried_again(drafts, code, words):
    drafts.reply = httpx.Response(code, json={})
    with pytest.raises(RuntimeError, match=words):
        outgoing.draft_message(["a@example.org"], "Hi", "text")
    key = outgoing.list_drafts()["drafts"][0]
    assert key["state"] == "pending"
    drafts.reply = None
    assert native.save_native_draft(key["id"])["state"] == "native_saved"


@pytest.mark.parametrize(
    "problem", [httpx.ReadTimeout("x"), httpx.Response(500), httpx.Response(504)]
)
def test_uncertain_save_is_never_repeated(drafts, problem):
    drafts.reply = problem
    with pytest.raises(RuntimeError, match="native_unknown"):
        outgoing.draft_message(["a@example.org"], "Hi", "text")
    assert len(drafts.saves()) == 1
    drafts.reply = None
    with pytest.raises(ValueError, match="Check the mailbox"):
        native.save_native_draft(outgoing.list_drafts()["drafts"][0]["id"])
    assert len(drafts.saves()) == 1


@pytest.mark.parametrize(
    "change",
    [
        dict(isDraft=False),
        dict(subject="Other"),
        dict(toRecipients=[person("", "evil@example.org")]),
        dict(bccRecipients=[]),
        dict(body={"contentType": "html", "content": "<p>Changed</p>"}),
    ],
)
def test_saved_copy_must_match(drafts, change):
    drafts.change = lambda saved: {**saved, **change}
    with pytest.raises(RuntimeError, match="native_unknown"):
        outgoing.draft_message(
            ["a@example.org"], "Hi", html="<p>Text</p>", bcc=["b@example.org"]
        )


def test_large_draft_is_stopped_first(drafts):
    big = base64.b64encode(b"x" * 3_000_000).decode()
    with pytest.raises(RuntimeError, match="2 MB"):
        outgoing.draft_message(
            ["a@example.org"],
            "Hi",
            "text",
            attachments=[
                dict(filename="a.bin", mime="application/octet-stream", data_base64=big)
            ],
        )
    assert (
        not drafts.saves() and outgoing.list_drafts()["drafts"][0]["state"] == "pending"
    )


def test_microsoft_cannot_send(drafts):
    row = outgoing.draft_message(["a@example.org"], "Hi", "text", stage_only=True)
    for call in (outgoing.send_draft, server.send_reply):
        with pytest.raises(ValueError, match="Sending disabled"):
            call(row["draft_id"])
    assert not server.get_capabilities()["send"] and server.get_capabilities()["drafts"]
    source = Path(graph.__file__).read_text()
    assert (
        "Mail.Send" not in source
        and "sendMail" not in source
        and source.count("/me/messages") == 1
    )


@pytest.mark.parametrize(
    "client,tenant",
    [
        ("", "example.org"),
        ("abc", "example.org"),
        (CLIENT, ""),
        (CLIENT, "a/b"),
        (CLIENT, "common"),
    ],
)
def test_settings_are_checked(client, tenant):
    with pytest.raises(ValueError):
        providers.settings(
            dict(
                MAIL_PROVIDER="microsoft",
                MAIL_ADDRESS=ADDRESS,
                MS_CLIENT_ID=client,
                MS_TENANT=tenant,
            )
        )


def test_secret_is_locked_to_the_app(box, monkeypatch):
    monkeypatch.setenv("MS_CLIENT_ID", CLIENT.replace("1", "2"))
    with pytest.raises(ValueError, match="unlock"):
        mail.credentials()


def test_stdio_starts_read_only(box):
    import asyncio
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def main():
        script = Path(__file__).resolve().parents[1] / "desktop.py"
        cfg = StdioServerParameters(
            command=sys.executable, args=["-I", str(script), str(box.profile)]
        )
        async with stdio_client(cfg) as (r, w), ClientSession(r, w) as s:
            await s.initialize()
            tools = (await s.list_tools()).tools
            data = json.loads(
                (await s.call_tool("get_capabilities", {})).content[0].text
            )
            return tools, data

    tools, data = asyncio.run(main())
    assert all(t.annotations.readOnlyHint for t in tools) and len(tools) == 21
    assert data["provider"] == "microsoft" and data["read_only"] and not data["send"]


def test_searches_stay_out_of_the_log(box, caplog):
    import logging

    caplog.set_level(logging.INFO)
    server.search_messages("privateword")
    assert "privateword" not in caplog.text and "graph.microsoft.com" not in caplog.text
