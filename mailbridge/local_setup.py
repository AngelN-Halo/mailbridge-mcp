"""Single-use, loopback-only Mail-in-a-Box desktop profile setup."""

import argparse
from http.server import HTTPServer, BaseHTTPRequestHandler
from html import escape
import secrets
from pathlib import Path
from time import monotonic
from urllib.parse import parse_qs
import webbrowser
from . import control, providers, setup

HEAD = """<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content="width=device-width, initial-scale=1"><title>MailBridge · Local setup</title><link rel=icon href="data:,"><style>
*{box-sizing:border-box}body{margin:0;background:#edf3f6;color:#122e48;font:17px/1.48 system-ui}main{max-width:540px;margin:6vh auto;padding:clamp(21px,5vw,42px);background:white;border-top:6px solid #08746b;overflow-wrap:anywhere}header{display:flex;align-items:center;gap:10px;font-size:21px;font-weight:750}svg{width:38px}h1{font-size:clamp(27px,5vw,34px);letter-spacing:-.04em;line-height:1.16;margin:22px 0 8px}p{color:#42566a;margin:8px 0 14px}dl{border-left:3px solid #08746b;padding:9px 14px;background:#f1f7f7;margin:16px 0 20px}dt{font-size:14px;color:#405768}dd{margin:0;font-weight:600}dd+dt{margin-top:7px}.note{border-left:4px solid #b25e09;background:#fff5e6;color:#5a3207;padding:10px 14px;margin-top:6px;font-size:16px}label{font-weight:650}input,button{width:100%;font:inherit;border-radius:6px;padding:12px}input{margin:7px 0 9px;border:1px solid #678098}button{margin-top:23px;background:#075e58;color:white;border:none;cursor:pointer;font-weight:700}button:hover{background:#064841}:focus-visible{outline:3px solid #2366dc;outline-offset:3px}[role=alert]{color:#94231c}@media(max-width:580px){main{margin:0;min-height:100vh;padding-top:18px}h1{margin-top:16px}}
</style><main><header><svg viewBox="0 0 40 32" aria-hidden=true fill="none" stroke="#08746b" stroke-width="3"><rect x="2" y="3" width="36" height="26" rx="4"/><path d="M3 6L20 18 37 6M3 26Q20 4 37 26"/></svg>MailBridge</header>"""


def form(address, host, error=False):
    warning = (
        '<p role="alert">Enter between 1 and 512 plain keyboard characters. Nothing was saved.</p>'
        if error
        else ""
    )
    return (
        HEAD
        + f"""<h1>Set up read-only access</h1><p>MailBridge will be able to read this mailbox. It can’t change mail or send anything.</p>
<dl><dt>Mailbox</dt><dd>{escape(address)}</dd><dt>Mail server (TLS port 993)</dt><dd>{escape(host)}</dd></dl>
<form method=post autocomplete=off>{warning}<label for=p>Mailbox password</label><input id=p type=password name=password maxlength=512 required autocomplete=off aria-describedby=note>
<div id=note class=note><strong>Your password is encrypted before it’s saved.</strong> MailBridge unlocks it automatically, so anyone who can use your account on this computer could too.</div><button>Save read-only profile</button></form></main></html>"""
    )


class LocalHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # Never log a setup link or input.

    def reply(self, status, body):
        payload = body.encode()
        self.send_response(status)
        for key, value in {
            "Content-Type": "text/html; charset=utf-8",
            "Content-Length": str(len(payload)),
            "Cache-Control": "no-store",
            "Referrer-Policy": "strict-origin",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; img-src data:; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
        }.items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(payload)

    def handle_form(self):
        s = self.server
        if self.headers.get_all("Host") != [s.origin[7:]]:
            return self.reply(403, "Wrong host")
        if self.path != s.route:
            return self.reply(404, "Not found")
        if s.finished or monotonic() >= s.expires:
            return self.reply(410, "Setup closed")
        if self.command == "GET":
            return self.reply(200, form(s.address, s.host))
        if (
            self.headers.get_all("Origin") != [s.origin]
            or self.headers.get_content_type() != "application/x-www-form-urlencoded"
        ):
            return self.reply(403, "Local form only")
        try:
            size = int(self.headers["Content-Length"] or "0")
            if (
                not 0 < size <= 2048
                or len(self.headers.get_all("Content-Length")) != 1
                or "Transfer-Encoding" in self.headers
            ):
                raise ValueError
            raw = self.rfile.read(size)
            if len(raw) != size:
                raise ValueError
            fields = parse_qs(
                raw.decode("ascii"), strict_parsing=True, max_num_fields=1
            )
            if set(fields) != {"password"}:
                raise ValueError
            setup.create(
                s.dest,
                s.address,
                fields["password"][0],
                18121,
                set(),
                provider="mailinabox",
                host=s.host,
            )
        except ValueError:
            return self.reply(400, form(s.address, s.host, True))
        except OSError:
            s.finished = True
            return self.reply(
                409,
                "Could not create a new profile. Check the directory before restarting setup.",
            )
        s.finished = True
        s.saved = True
        self.reply(
            200,
            HEAD
            + "<h1>Read-only profile saved</h1><p>We haven’t connected to your mailbox yet. Go back to your terminal for the settings your AI app needs, then close this tab.</p></main></html>",
        )

    do_GET = do_POST = handle_form


class LocalServer(HTTPServer):
    def get_request(self):
        sock, addr = super().get_request()
        sock.settimeout(4)
        return sock, addr


def wizard(dest, address, host):
    providers.settings(
        dict(MAIL_PROVIDER="mailinabox", MAIL_ADDRESS=address, MAIL_HOST=host)
    )
    if dest.is_relative_to(control.ROOT):
        raise ValueError("Keep your private profile outside the source folder")
    if dest.exists() or dest.is_symlink():
        raise FileExistsError("Choose a new profile directory")
    s = LocalServer(("127.0.0.1", 0), LocalHandler)
    s.dest, s.address, s.host = dest, address, host
    s.origin = f"http://127.0.0.1:{s.server_port}"
    s.route = "/" + secrets.token_urlsafe(32)
    s.url = s.origin + s.route
    s.finished = s.saved = False
    s.expires = monotonic() + 600
    s.timeout = 1
    return s


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("address")
    parser.add_argument("host")
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    try:
        server = wizard(
            args.directory.expanduser().resolve(), args.address.strip(), args.host
        )
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    with server as s:
        if not webbrowser.open(s.url):
            raise SystemExit("Start setup from the desktop with a local browser.")
        while not s.finished and monotonic() < s.expires:
            s.handle_request()
        if not s.saved:
            raise SystemExit(
                "Setup closed without confirmation. Check the profile before retrying."
            )
        print("Profile saved. No mailbox connection made. Add this to your MCP client:")
        print(control.client_settings(s.dest))


if __name__ == "__main__":
    main()
