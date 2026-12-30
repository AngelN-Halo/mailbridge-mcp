"""Trusted local profile -> immutable transport configuration. No client-supplied endpoints."""

import os
import re
import smtplib
import ssl
from contextlib import contextmanager
from dataclasses import dataclass


@dataclass(frozen=True)
class Provider:
    name: str
    address: str
    login: str
    host: str
    smtp_host: str
    smtp_port: int

    @property
    def binding(self):
        return "|".join((self.name, self.address, self.login, self.host))

    @contextmanager
    def submission(self, password):
        context = ssl.create_default_context()
        if self.smtp_port == 587:
            with smtplib.SMTP(self.smtp_host, 587, timeout=30) as client:
                client.starttls(context=context)
                client.login(self.address, password)
                yield client
        else:
            with smtplib.SMTP_SSL(
                self.smtp_host, 465, timeout=30, context=context
            ) as client:
                client.login(self.address, password)
                yield client


def hostname(value):
    if len(value) > 253 or not re.fullmatch(
        r"(?:[a-zA-Z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[a-zA-Z]{2,63}", value
    ):
        raise ValueError(
            "Enter a fully qualified certificate hostname, without a port or URL"
        )
    return value.lower()


def settings(env=None):
    env = os.environ if env is None else env
    name = env.get("MAIL_PROVIDER", "yahoo")
    address = env.get("MAIL_ADDRESS", "").strip()
    if not re.fullmatch(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", address):
        raise ValueError("Expected a mailbox address")
    custom = env.get("MAIL_HOST", "")
    smtp = env.get("MAIL_SUBMISSION_HOST", "")
    port = env.get("MAIL_SUBMISSION_PORT", "")
    if name in ("mailinabox", "imap"):
        host = hostname(custom)
        if port not in ("", "465", "587") or (name == "mailinabox" and (smtp or port)):
            raise ValueError("Invalid submission configuration")
        return Provider(
            name, address, address, host, hostname(smtp or host), int(port or "465")
        )
    if custom or smtp or port:
        raise ValueError("Cannot override preset servers")
    if name == "yahoo":
        return Provider(
            name, address, address, "imap.mail.yahoo.com", "smtp.mail.yahoo.com", 465
        )
    if name == "microsoft":
        guid = r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}"
        tenant = env.get("MS_TENANT", "")
        if not re.fullmatch(guid, env.get("MS_CLIENT_ID", "")):
            raise ValueError(
                "Expected the Application (client) ID from Microsoft Entra"
            )
        if tenant != "consumers" and not re.fullmatch(guid, tenant):
            hostname(tenant)
        return Provider(name, address, address, "graph.microsoft.com", "", 0)
    if name == "gmail":
        return Provider(name, address, address, "imap.gmail.com", "smtp.gmail.com", 465)
    if name == "icloud":
        login = (
            address
            if env.get("APPLE_LOGIN", "short") == "full"
            else address.split("@")[0]
        )
        return Provider(
            name, address, login, "imap.mail.me.com", "smtp.mail.me.com", 587
        )
    raise ValueError("Unsupported provider")


def special(role):
    from . import reading

    if role not in ("Drafts", "Archive", "Trash"):
        raise ValueError("Unknown folder type")
    if os.getenv("MAIL_PROVIDER") == "microsoft":
        return role
    if role != "Drafts" and os.getenv("MAIL_PROVIDER", "yahoo") == "yahoo":
        return role
    label = "\\" + role.lower()
    if role == "Archive" and os.getenv("MAIL_PROVIDER") == "gmail":
        label = r"\all"  # Gmail archives by leaving mail only in All Mail
    candidates = []
    names = set()
    for folder in reading.list_folders()["folders"]:
        flags = {f.lower() for f in folder["flags"]}
        if r"\noselect" in flags:
            continue
        names.add(folder["name"])
        if label in flags:
            candidates.append(folder["name"])
    if not candidates and os.getenv("MAIL_PROVIDER") == "icloud":
        # Apple doesn't label Drafts or Archive, but its folder names are fixed.
        name = "Deleted Messages" if role == "Trash" else role
        if name not in names:
            raise ValueError(
                f"This iCloud mailbox has no {name} folder yet. Open icloud.com/mail once, then try again"
            )
        return name
    if len(candidates) != 1:
        raise ValueError(f"Cannot uniquely identify {role} on this server")
    return candidates[0]
