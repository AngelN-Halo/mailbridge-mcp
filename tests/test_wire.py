"""Loopback-only protocol fixture. No actual provider credentials or network calls."""

import email.policy
import email
import socket
import ssl
import socketserver
import subprocess
import threading
import pytest
from mailbridge import setup, outgoing, native


@pytest.mark.parametrize(
    "provider,endpoint",
    [
        ("yahoo", "imap.mail.yahoo.com"),
        ("icloud", "imap.mail.me.com"),
        ("gmail", "imap.gmail.com"),
        ("mailinabox", "box.example.invalid"),
        ("imap", "mail.example.invalid"),
    ],
)
@pytest.mark.parametrize("formatted", [False, True])
def test_roundtrip(tmp_path, monkeypatch, provider, endpoint, formatted):
    profile = tmp_path / "fixture"
    setup.create(
        profile,
        "fixture@example.invalid",
        "synthetic",
        18121,
        setup.PRESETS["assistant"],
        provider=provider,
        host=endpoint if provider in ("imap", "mailinabox") else "",
    )
    for key, value in setup.profile(profile).items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("AUDIT_DB", str(profile / "state.db"))
    cert = tmp_path / "ca.pem"
    key = tmp_path / "fixture.key"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "ec",
            "-pkeyopt",
            "ec_paramgen_curve:P-256",
            "-nodes",
            "-subj",
            "/CN=Fixture",
            "-addext",
            "subjectAltName=DNS:" + endpoint,
            "-days",
            "1",
            "-keyout",
            key,
            "-out",
            cert,
        ],
        check=True,
        capture_output=True,
    )
    monkeypatch.setenv("SSL_CERT_FILE", str(cert))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    saved = []

    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            def send(line):
                self.wfile.write(line + b"\r\n")

            send(b"* OK test mailbox")
            while line := self.rfile.readline():
                tag, cmd, *rest = line.strip().split()
                if cmd == b"CAPABILITY":
                    send(b"* CAPABILITY IMAP4rev1 UIDPLUS")
                elif cmd == b"LOGIN":
                    assert rest == [
                        b"fixture"
                        if provider == "icloud"
                        else b"fixture@example.invalid",
                        b'"synthetic"',
                    ]
                elif cmd == b"LIST":
                    send(rb'* LIST (\Drafts) "/" "My Drafts"')
                elif cmd == b"APPEND":
                    assert rb'"My Drafts" (\Draft \Seen)' in line
                    send(b"+ continue")
                    saved.append(self.rfile.read(int(rest[-1][1:-1])))
                    assert self.rfile.readline() == b"\r\n"
                    send(tag + b" OK [APPENDUID 77 5] saved")
                    continue
                elif cmd == b"EXAMINE":
                    send(b"* 1 EXISTS")
                    send(b"* OK [UIDVALIDITY 77] stable")
                elif cmd == b"UID":
                    assert b"FETCH 5" in line and b"BODY.PEEK" in line
                    send(
                        rb"* 1 FETCH (UID 5 FLAGS (\Seen) BODY[]<0> {"
                        + str(len(saved[0])).encode()
                        + b"}"
                    )
                    send(saved[0] + b")")
                elif cmd == b"LOGOUT":
                    send(b"* BYE done")
                    return
                else:
                    raise AssertionError(cmd)
                send(tag + b" OK done")

    with socketserver.TCPServer(("127.0.0.1", 0), Handler) as server:
        server.socket = ctx.wrap_socket(server.socket, server_side=True)
        connect = socket.create_connection

        def local(addr, *args, **kwargs):
            assert addr == (endpoint, 993)
            return connect(server.server_address, timeout=4)

        monkeypatch.setattr(socket, "create_connection", local)
        worker = threading.Thread(
            target=server.serve_forever, args=(0.01,), daemon=True
        )
        worker.start()
        try:
            result = outgoing.draft_message(
                ["someone@example.invalid"],
                "hello",
                "draft text",
                html="<p>Initial</p>" if formatted else None,
                stage_only=formatted,
                attachments=[
                    dict(filename="note.txt", mime="text/plain", data_base64="bm90ZQ==")
                ],
            )
            if formatted:
                assert not saved
                key = result["draft_id"]
                outgoing.update_draft(
                    key,
                    html='<h2 style="color: #226688">Updated</h2><table><tr><td>Résumé</td></tr></table>',
                )
                result = native.save_native_draft(key)
                with pytest.raises(ValueError):
                    outgoing.update_draft(key, html="<p>Must not overwrite</p>")
            assert result["state"] == "native_saved"
            assert native.save_native_draft(result["draft_id"]) == result
            assert len(saved) == 1
            msg = email.message_from_bytes(saved[0], policy=email.policy.default)
            if formatted:
                markup = msg.get_body(("html",)).get_content()
                assert (
                    "Initial" not in markup
                    and "<table>" in markup
                    and "#226688" in markup
                )
                assert (
                    msg.get_body(("plain",)).get_content().splitlines()[0] == "Updated"
                )
                assert "Résumé" in msg.get_body(("plain",)).get_content()
            else:
                assert msg.get_body().get_content().strip() == "draft text"
            assert next(msg.iter_attachments()).get_payload(decode=True) == b"note"
        finally:
            server.shutdown()
            worker.join(4)


def test_uses_features_announced_after_sign_in(monkeypatch):
    """Dovecot lists MOVE and UIDPLUS only once the user has signed in."""
    import imaplib
    from mailbridge import mail

    class Client:
        def __init__(self, *args, **kwargs):
            self.signed_in = False
            self.capabilities = ("IMAP4REV1",)

        def login(self, user, password):
            self.signed_in = True

        def capability(self):
            extra = b" move UIDPLUS" if self.signed_in else b""
            return "OK", [b"IMAP4rev1" + extra]

    monkeypatch.setattr(imaplib, "IMAP4_SSL", Client)
    monkeypatch.setenv("MAIL_PROVIDER", "yahoo")
    monkeypatch.setenv("MAIL_ADDRESS", "fixture@example.invalid")
    monkeypatch.setenv("MAIL_PASSWORD", "synthetic")
    assert {"MOVE", "UIDPLUS"} <= set(mail.open_imap().capabilities)
