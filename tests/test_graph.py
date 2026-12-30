"""A fake Microsoft. No real account, credentials or network."""

import base64
import json
import sys
from pathlib import Path
from urllib.parse import unquote

import httpx
import pytest
from mailbridge import control, graph, mail, native, providers, reading, server, setup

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
        assert url.host == "graph.microsoft.com" and request.method == "GET"
        assert "ImmutableId" in request.headers["Prefer"]
        if self.override:
            reply, self.override = self.override, None
            return reply
        assert request.headers["Authorization"].startswith("Bearer access-")
        return self.mail(path.removeprefix("/v1.0/me/"), dict(url.params))

    def login(self, path, form):
        assert path.startswith("/example.org/") and form["client_id"] == CLIENT
        assert "Mail.Read" in form.get(
            "scope", "Mail.Read"
        ) and "Write" not in form.get("scope", "")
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
            return ok(dict(value=self.files))
        if rest.endswith("$value"):
            return httpx.Response(200, content=b"hello")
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
    answers = iter(["6", ADDRESS, CLIENT, "y", "y"])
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


def test_changes_are_impossible(box, tmp_path):
    with pytest.raises(ValueError, match="read-only"):
        mail.open_imap()
    with pytest.raises(ValueError, match="read-only"):
        setup.configure(box.profile, {"ALLOW_COMPOSE"})
    with pytest.raises(ValueError, match="read-only"):
        setup.create(
            tmp_path / "x",
            ADDRESS,
            "r",
            48121,
            {"ALLOW_MOVE"},
            provider="microsoft",
            client_id=CLIENT,
            tenant="example.org",
        )
    server.list_messages()
    assert {m for m, host, *_ in box.seen if host == "graph.microsoft.com"} == {"GET"}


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
