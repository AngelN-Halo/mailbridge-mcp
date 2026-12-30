"""Save to the server-designated Drafts mailbox, never SMTP."""

import email
import email.policy
import email.utils
import hashlib
import os
import re
from . import mail, outgoing, reading, store


def folder():
    from .providers import special

    return special("Drafts")


def list_native_drafts(limit: int = 25) -> dict:
    """List real mailbox Drafts, newest first, read-only."""
    return mail.find_messages(folder(), limit)


def get_native_draft(message_id: str) -> dict:
    """Read a real mailbox Draft by its mailbox message ID, without marking read."""
    if reader := mail.graph():
        msg = reader.draft_message(message_id)
    else:
        if mail.decode_id(message_id)[0] != folder():
            raise ValueError("Expected a mailbox Drafts message ID")
        msg = reading.body_message(message_id)
    return dict(
        mail.message_details(msg),
        cc=str(msg.get("Cc", "")),
        bcc=str(msg.get("Bcc", "")),
    )


def native_mode():
    return os.getenv("DRAFT_STORAGE", "local").strip().lower() in ("native", "yahoo")


def auto_save(key):
    try:
        return save_native_draft(key)
    except Exception as exc:
        state = store.get_draft(key)["state"]
        if state == "pending" and isinstance(exc, ValueError):
            raise RuntimeError(
                f"Not saved to the mailbox: {exc}. Draft {key} is kept locally; use save_native_draft to try again. Do not recreate."
            ) from None
        raise RuntimeError(
            f"Draft {key} state {state}; check the mailbox and local status before proceeding. Do not recreate or resend."
        ) from None


def _content(msg):
    headers = tuple(
        tuple(map(str, msg.get_all(k, [])))
        for k in (
            "From",
            "To",
            "Cc",
            "Bcc",
            "Subject",
            "Message-ID",
            "In-Reply-To",
            # Yahoo supplies its own References for threading.
        )
    )
    parts = [
        (
            p.get_content_type(),
            p.get_filename(),
            hashlib.sha256(p.get_payload(decode=True)).digest(),
        )
        for p in msg.walk()
        if not p.is_multipart()
    ]
    return headers, parts


def _parse(raw):
    return email.message_from_bytes(raw, policy=email.policy.default)


def _verify(client, name, validity, uid, raw):
    if not re.fullmatch("[1-9][0-9]*", uid) or mail.select(client, name) != validity:
        raise ValueError("Draft ID changed")
    result = reading._ok(
        client.uid("FETCH", uid, f"(FLAGS BODY.PEEK[]<0.{len(raw) + 65536}>)")
    )
    meta, saved = mail.parse_response(result)
    flags = re.search(
        rb"FLAGS\s+\(([^)]*)\)",
        b" ".join([meta] + [p for p in result if isinstance(p, bytes)]),
        re.I,
    )
    if (
        not flags
        or b"\\deleted" in flags[1].lower().split()
        or _content(_parse(raw)) != _content(_parse(saved))
    ):
        raise ValueError("Draft contents not verified")
    return mail.encode_id(name, validity, uid)


def _record(row, expected, state, detail):
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        current = store._load(db, row["id"])
        if current["state"] != expected or current["snapshot"] != row["snapshot"]:
            raise ValueError("Draft changed; check its current state")
        db.execute("UPDATE drafts SET state=? WHERE id=?", (state, row["id"]))
        store.audit(db, row, "save_native_draft", "mcp", state, detail)


def _receipt(key, mid):
    return dict(
        draft_id=key,
        message_id=mid,
        state="native_saved",
        notice="Saved to mailbox Drafts, not sent. Review, edit and send in your mail app. Do not recreate.",
    )


def save_native_draft(draft_id: str) -> dict:
    """Copy one pending local draft to mailbox Drafts, with frozen attachments. Never sends. Returns prior receipt on duplicate."""
    outgoing._require("ALLOW_SAVE_DRAFTS")
    row = store.get_draft(draft_id, include_data=True)
    if row["state"] == "native_saved":
        with store.connect() as db:
            mid = db.execute(
                "SELECT detail FROM audit WHERE draft_id=? AND status='native_saved' ORDER BY id DESC LIMIT 1",
                (draft_id,),
            ).fetchone()[0]
        return _receipt(draft_id, mid)
    if row["state"] != "pending":
        raise ValueError(
            "Only pending local drafts can be saved. Check the mailbox before creating another."
        )
    outgoing._check(row)
    msg, raw = _wire(row)
    if reader := mail.graph():
        return _save_graph(reader, row, raw)
    name = folder()
    with reading._connection() as client:
        _record(row, "pending", "native_saving", str(msg["Message-ID"]))
        try:
            status, _ = client.append(
                mail.folder_name(name), r"(\Draft \Seen)", None, raw
            )
            if status != "OK":
                raise RuntimeError("APPEND not confirmed")
            validity, uid = client.response("APPENDUID")[1][0].decode("ascii").split()
            mid = _verify(client, name, validity, uid, raw)
        except Exception as exc:
            _record(row, "native_saving", "native_unknown", type(exc).__name__)
            raise RuntimeError(
                "Unconfirmed mailbox save; check Drafts. Do not retry or recreate."
            ) from None
    _record(row, "native_saving", "native_saved", mid)
    return _receipt(draft_id, mid)


def _save_graph(reader, row, raw):
    msg = _parse(raw)
    reader.ready(raw)
    _record(row, "pending", "native_saving", str(msg["Message-ID"]))
    try:
        mid = reader.verify_draft(reader.save_draft(raw), msg)
    except reader.Refused as exc:
        _record(row, "native_saving", "pending", "refused")
        raise ValueError(str(exc)) from None
    except Exception as exc:
        _record(row, "native_saving", "native_unknown", type(exc).__name__)
        raise RuntimeError(
            "Unconfirmed mailbox save; check Drafts. Do not retry or recreate."
        ) from None
    _record(row, "native_saving", "native_saved", mid)
    return _receipt(row["id"], mid)


def _wire(row, original_id=None):
    msg = outgoing.message(row, os.environ["MAIL_ADDRESS"].strip())
    if original_id:
        msg.replace_header("Message-ID", original_id)
    msg["Date"] = email.utils.formatdate(localtime=False)
    if row.get("bcc"):
        msg["Bcc"] = ", ".join(row["bcc"])
    raw = msg.as_bytes(policy=email.policy.SMTP.clone(cte_type="7bit"))
    return msg, raw


def reconcile(draft_id):
    """Recover a receipt without writing anything to the mailbox."""
    outgoing._require("ALLOW_SAVE_DRAFTS")
    row = store.get_draft(draft_id, include_data=True)
    if mail.graph():
        raise ValueError("Check Drafts in Outlook")
    if row["state"] != "native_unknown":
        raise ValueError("Expected an uncertain save")
    with store.connect() as db:
        (entry,) = db.execute(
            "SELECT detail FROM audit WHERE draft_id=? AND action='save_native_draft' AND status='native_saving'",
            (draft_id,),
        ).fetchall()
    mid = entry[0]
    if not re.fullmatch(r"<[a-zA-Z0-9._@-]+>", mid):
        raise ValueError("Invalid original ID")
    name = folder()
    with reading._connection() as client:
        validity = mail.select(client, name)
        (uid,) = mail.search_uids(client, ["HEADER", "Message-ID", f'"{mid}"'])
        receipt = _verify(client, name, validity, uid, _wire(row, mid)[1])
    _record(row, "native_unknown", "native_saved", receipt)
    return _receipt(draft_id, receipt)
