"""Local, interactive account provisioning. No credentials enter MCP."""

import argparse
import getpass
import os
from pathlib import Path
import re
import secrets
import sys
import warnings
from . import vault

FEATURES = (
    "ALLOW_HTML_READ",
    "ALLOW_ATTACHMENT_READ",
    "ALLOW_ATTACHMENT_DOWNLOAD",
    "ALLOW_REPLY",
    "ALLOW_COMPOSE",
    "ALLOW_FORWARD",
    "ALLOW_SEND_ATTACHMENTS",
    "ALLOW_MARK_READ",
    "ALLOW_STAR",
    "ALLOW_CREATE_FOLDER",
    "ALLOW_COPY",
    "ALLOW_MOVE",
    "ALLOW_ARCHIVE",
    "ALLOW_TRASH",
    "ALLOW_BULK_MOVE",
    "ALLOW_BULK_TRASH",
    "ALLOW_CALENDAR_READ",
)
READ_FEATURES = {
    "ALLOW_HTML_READ",
    "ALLOW_ATTACHMENT_READ",
    "ALLOW_ATTACHMENT_DOWNLOAD",
    "ALLOW_CALENDAR_READ",
}


PRESETS = {
    "read": set(),
    "assistant": {
        "ALLOW_HTML_READ",
        "ALLOW_ATTACHMENT_READ",
        "ALLOW_ATTACHMENT_DOWNLOAD",
        "ALLOW_REPLY",
        "ALLOW_COMPOSE",
        "ALLOW_FORWARD",
        "ALLOW_SEND_ATTACHMENTS",
    },
}
PRESETS["organize"] = PRESETS["assistant"] | {
    "ALLOW_MARK_READ",
    "ALLOW_MOVE",
    "ALLOW_STAR",
    "ALLOW_COPY",
    "ALLOW_ARCHIVE",
    "ALLOW_CREATE_FOLDER",
}


def validate_provider(provider, features):
    if provider == "microsoft" and set(features) - READ_FEATURES - PRESETS["assistant"]:
        raise ValueError("Microsoft accounts can read mail and save drafts only")
    if provider == "imap" and "ALLOW_CALENDAR_READ" in features:
        raise ValueError("Calendars aren't available for this provider yet")


def validate(features):
    if set(features) - set(FEATURES):
        raise ValueError("Unknown permission")
    for key, required in {
        "ATTACHMENT_DOWNLOAD": ["ATTACHMENT_READ"],
        "ARCHIVE": ["MOVE"],
        "TRASH": ["MOVE"],
        "BULK_MOVE": ["MOVE"],
        "BULK_TRASH": ["TRASH", "BULK_MOVE"],
    }.items():
        if "ALLOW_" + key in features and any(
            "ALLOW_" + k not in features for k in required
        ):
            raise ValueError(f"{key} requires {', '.join(required)}")


def profile(directory):
    directory = directory.resolve()
    p = directory / ".env"
    for path in (directory, p, directory / "client-token"):
        if (
            path.is_symlink()
            or path.stat().st_uid != os.getuid()
            or path.stat().st_mode & 0o077
        ):
            raise ValueError("Use a private profile owned by this user")
    rows = p.read_text().splitlines()
    data = dict(line.split("=", 1) for line in rows)
    repeated = len(rows) != len(data)
    data.setdefault("ALLOW_CALENDAR_READ", "false")  # profiles made before 0.1.3
    if (
        repeated
        or data.get("ACCOUNT_FILE") != str(p)
        or not re.fullmatch(
            "mailbridge-[a-f0-9]{16}", data.get("COMPOSE_PROJECT_NAME", "")
        )
        or data.get("ALLOW_DIRECT_SEND") != "false"
        or data.get("DRAFT_STORAGE") != "native"
        or any(data.get(k) not in ("true", "false") for k in FEATURES)
        or not re.fullmatch("[A-Za-z0-9_-]{48}", data.get("MCP_BEARER_TOKEN", ""))
        or data["MCP_BEARER_TOKEN"] != (directory / "client-token").read_text().strip()
        or not 1024 <= int(data.get("LOCAL_PORT", 0)) <= 65535
        or ("MAIL_SECRET" in data) == ("MAIL_PASSWORD_B64" in data)
        or ("MAIL_SECRET" in data) != ("KEY_FILE" in data)
    ):
        raise ValueError("Invalid wizard profile or mismatched client token")
    if "KEY_FILE" in data:
        key = Path(data["KEY_FILE"])
        if not key.is_absolute() or key.resolve().is_relative_to(directory):
            raise ValueError("Keep the sign-in key outside the profile")
    from . import oauth
    from .providers import settings

    settings(data)
    oauth.settings(data)
    selected = {k for k in FEATURES if data[k] == "true"}
    validate(selected)
    validate_provider(data.get("MAIL_PROVIDER"), selected)
    if (
        data.get("MAIL_READ_ONLY") != read_only(selected)
        or data.get("ALLOW_SAVE_DRAFTS") != "true"
    ):
        raise ValueError("Profile permission mismatch")
    return data


def read_only(features):
    return str(not set(features).difference(READ_FEATURES)).lower()


def configure(directory, features):
    validate(features)
    data = profile(directory)
    validate_provider(data.get("MAIL_PROVIDER"), features)
    data["MAIL_READ_ONLY"] = read_only(features)
    data.update({k: str(k in features).lower() for k in FEATURES})
    _replace(directory, data)


def web_access(directory, issuer="", resource="", users=(), clients=()):
    """Turn on sign-in for an internet-facing connection, or off when left empty."""
    from . import oauth

    data = profile(directory)
    for name in oauth.NAMES:
        data.pop(name, None)
    values = (issuer, resource, ",".join(users), ",".join(clients))
    if any(values):
        data.update(zip(oauth.NAMES, values))
        oauth.settings(data)
    _replace(directory, data)


def replace_secret(directory, secret):
    """Encrypt a new sign-in for an existing profile, checking it before saving."""
    data = profile(directory)
    data.pop("MAIL_PASSWORD_B64", None)
    if "KEY_FILE" not in data:
        data["KEY_FILE"] = str(vault.new_key(data["COMPOSE_PROJECT_NAME"]))
    key = vault.read_key(data["KEY_FILE"])
    data["MAIL_SECRET"] = vault.lock(secret, key, data)
    if vault.unlock(data["MAIL_SECRET"], key, data) != secret:
        raise ValueError("Encryption check failed; nothing was changed")
    _replace(directory, data)


def encrypt(directory):
    """Convert a profile made before 0.1.2. Returns False when already encrypted."""
    import base64

    data = profile(directory)
    if "MAIL_SECRET" in data:
        return False
    raw = base64.b64decode(data["MAIL_PASSWORD_B64"], altchars=b"-_", validate=True)
    replace_secret(directory, raw.decode("ascii"))
    return True


def _replace(directory, data):
    import tempfile

    with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False) as tmp:
        tmp.writelines(f"{k}={v}\n" for k, v in data.items())
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(tmp.name, directory / ".env")


def write_private(path, text):
    with os.fdopen(
        os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w"
    ) as f:
        f.write(text)


PERSONAL_MICROSOFT = ("outlook.com", "hotmail.com", "live.com", "msn.com")


def choose_provider():
    from .providers import hostname

    print(
        "1 Yahoo Mail   2 Apple iCloud   3 Gmail   4 Mail-in-a-Box   5 Other IMAP over TLS   6 Microsoft 365"
    )
    choice = input("Provider [1]: ").strip() or "1"
    if choice not in ("1", "2", "3", "4", "5", "6"):
        raise ValueError("Unknown provider")
    provider = ("yahoo", "icloud", "gmail", "mailinabox", "imap", "microsoft")[
        int(choice) - 1
    ]
    options = {"provider": provider}
    if provider in ("mailinabox", "imap"):
        host = hostname(input("Trusted IMAP server hostname (TLS port 993): ").strip())
        if input(
            f"Send mailbox login only to {host}:993 over verified TLS? [y/N] "
        ).lower() not in ("y", "yes"):
            raise SystemExit("Cancelled before collecting credentials.")
        options["host"] = host
    elif provider == "icloud":
        options["apple_login"] = (
            "full"
            if input(
                "Use full address for Apple IMAP login instead of short name? [y/N] "
            ).lower()
            in ("yes", "y")
            else "short"
        )
    return options


def prompt():
    options = choose_provider()
    user = input("Mailbox address: ").strip()
    if options["provider"] == "microsoft":
        from . import graph

        client = input("Application (client) ID from Microsoft Entra: ").strip().lower()
        domain = user.rpartition("@")[2].lower()
        tenant = "consumers" if domain in PERSONAL_MICROSOFT else domain
        options.update(client_id=client, tenant=tenant)
        from .providers import settings

        settings(
            dict(
                MAIL_PROVIDER="microsoft",
                MAIL_ADDRESS=user,
                MS_CLIENT_ID=client,
                MS_TENANT=tenant,
            )
        )
        password = graph.sign_in(user, client, tenant)
    elif options["provider"] in ("yahoo", "icloud", "gmail"):
        password = "".join(
            getpass.getpass(
                "App-specific password, not your sign-in password (hidden): "
            ).split()
        )
    else:
        password = getpass.getpass("IMAP password for this mailbox (hidden): ")
    return user, password, options


def create(
    directory,
    username,
    password,
    port,
    features,
    *,
    provider="yahoo",
    host="",
    apple_login="short",
    client_id="",
    tenant="",
):
    from .providers import settings as resolve

    validate(features)
    validate_provider(provider, features)
    directory = directory.resolve()
    if not re.fullmatch(r"[/A-Za-z0-9_.-]+", str(directory)):
        raise ValueError("Use a simple private path without spaces")
    if (
        username != username.strip()
        or not password
        or len(password) > (16_384 if provider == "microsoft" else 512)
        or not password.isascii()
        or not password.isprintable()
    ):
        raise ValueError("Use a valid mailbox and printable ASCII provider secret")
    if not 1024 <= port <= 65535 or apple_login not in ("short", "full"):
        raise ValueError("Invalid port or login format")
    options = dict(
        MAIL_PROVIDER=provider,
        MAIL_HOST=host,
        MAIL_ADDRESS=username,
        APPLE_LOGIN=apple_login,
    )
    if provider == "microsoft":
        options.update(MS_CLIENT_ID=client_id, MS_TENANT=tenant)
    resolve(options)
    name = "mailbridge-" + secrets.token_hex(8)
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    key = vault.new_key(name)
    token = secrets.token_urlsafe(36)
    settings = dict(
        COMPOSE_PROJECT_NAME=name,
        ACCOUNT_FILE=str(directory / ".env"),
        LOCAL_PORT=port,
        **options,
        MAIL_SECRET=vault.lock(password, vault.read_key(key), options),
        KEY_FILE=str(key),
        MCP_BEARER_TOKEN=token,
        DRAFT_STORAGE="native",
        ALLOW_SAVE_DRAFTS="true",
        ALLOW_DIRECT_SEND="false",
        MAIL_READ_ONLY=read_only(features),
    )
    settings.update({k: str(k in features).lower() for k in FEATURES})
    write_private(
        directory / ".env", "".join(f"{k}={v}\n" for k, v in settings.items())
    )
    write_private(directory / "client-token", token + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "directory", type=Path, help="New private directory outside the source tree"
    )
    args = parser.parse_args()
    if not sys.stdin.isatty():
        parser.error("Use an interactive terminal")
    warnings.simplefilter("error", getpass.GetPassWarning)
    username, password, options = prompt()
    port = int(input("Unused loopback port [18121]: ") or 18121)
    print(
        "Basic search and reading are enabled. Prepared mail is saved in your Drafts folder; only you send in your mail app."
    )
    features = {
        key
        for key in FEATURES
        if input(f"Enable {key[6:].replace('_', ' ').lower()}? [y/N] ").strip().lower()
        == "y"
    }
    create(args.directory, username, password, port, features, **options)
    print(
        f"Created private profile. Start with python3 -m mailbridge.control start --profile {args.directory.resolve()}"
    )
    print(
        f"Client: http://127.0.0.1:{port}/mcp • use client-token in the secure bearer field, never chat."
    )


if __name__ == "__main__":
    main()
