"""Microsoft Graph mail. Reads use GET. The only write creates a draft; nothing can send."""

import base64
import hashlib
import json
import os
import re
import tempfile
import time
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import format_datetime, formataddr
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx

from . import vault

LOGIN = "https://login.microsoftonline.com"
GRAPH = "https://graph.microsoft.com/v1.0"
SCOPE = "openid profile offline_access https://graph.microsoft.com/Mail.Read"
CALENDAR = "openid profile offline_access https://graph.microsoft.com/Calendars.Read"
WRITE = "openid profile offline_access https://graph.microsoft.com/Mail.ReadWrite"
MAX_JSON = 8_000_000
MAX_DRAFT = 4_000_000
SCAN = 250
AGAIN = "Sign in to Microsoft again with: python -m mailbridge.control sign-in"
WELL_KNOWN = {
    "inbox": "inbox",
    "drafts": "drafts",
    "sent items": "sentitems",
    "deleted items": "deleteditems",
    "archive": "archive",
    "junk email": "junkemail",
}
ALIASES = {"sent": "sentitems", "trash": "deleteditems", "junk": "junkemail"}
ROLES = {
    "drafts": "Drafts",
    "sentitems": "Sent",
    "deleteditems": "Trash",
    "archive": "Archive",
    "junkemail": "Junk",
}
ROW = "id,internetMessageId,from,toRecipients,subject,sentDateTime,receivedDateTime,isRead,flag,importance,hasAttachments"
_access = {}


class SignInProblem(ValueError):
    """Safe to show: never contains codes, tokens or Microsoft's raw text."""


def _http():
    return httpx.Client(timeout=30, follow_redirects=False, trust_env=False)


# --- Sign-in


def _post(client, tenant, path, data):
    try:
        reply = client.post(f"{LOGIN}/{tenant}/oauth2/v2.0/{path}", data=data)
        return reply.json()
    except (httpx.HTTPError, ValueError):
        raise SignInProblem("Could not reach Microsoft's sign-in service") from None


def _explain(reply):
    """Turn a Microsoft error into plain steps without repeating its details."""
    text = str(reply.get("error_description", ""))
    for code, hint in {
        "AADSTS7000218": "Turn on 'Allow public client flows' for the app in Microsoft Entra",
        "AADSTS700016": "That application ID wasn't found in your organization",
        "AADSTS90002": "Microsoft doesn't recognize your organization's domain",
        "AADSTS65001": "The app still needs approval in Microsoft Entra: Mail.Read for mail, Mail.ReadWrite for drafts, Calendars.Read for calendars",
        "AADSTS90094": "Your organization's admin has to approve the app first",
        "AADSTS530036": "Your organization blocks sign-in with a code",
        "AADSTS53003": "Your organization's security policy blocked this sign-in",
    }.items():
        if re.search(code + r"\b", text):
            return hint
    error = str(reply.get("error", ""))
    if error in ("authorization_declined", "access_denied"):
        return "The sign-in was declined"
    if error == "expired_token":
        return "The code expired. Start again for a new one"
    return "Microsoft refused the sign-in"


def _claims(token):
    try:
        part = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (AttributeError, IndexError, ValueError):
        raise SignInProblem(
            "Microsoft returned an unexpected sign-in response"
        ) from None


def sign_in(
    address,
    client_id,
    tenant,
    say=print,
    pause=time.sleep,
    calendar=False,
    drafts=False,
):
    """Sign in on Microsoft's page. Returns a renewable sign-in to encrypt."""
    scope = SCOPE + (" https://graph.microsoft.com/Calendars.Read" if calendar else "")
    if drafts:
        scope += " https://graph.microsoft.com/Mail.ReadWrite"
    with _http() as client:
        start = _post(
            client, tenant, "devicecode", dict(client_id=client_id, scope=scope)
        )
        if "device_code" not in start:
            raise SignInProblem(_explain(start))
        minutes = int(start["expires_in"]) // 60
        say(
            f"Open {start['verification_uri']} in your browser and enter {start['user_code']}"
        )
        say(f"Sign in as {address}. The code lasts about {minutes} minutes.")
        end = time.monotonic() + int(start["expires_in"])
        wait = int(start.get("interval", 5))
        while time.monotonic() < end:
            pause(wait)
            reply = _post(
                client,
                tenant,
                "token",
                dict(
                    client_id=client_id,
                    device_code=start["device_code"],
                    grant_type="urn:ietf:params:oauth:grant-type:device_code",
                ),
            )
            if reply.get("error") == "authorization_pending":
                continue
            if reply.get("error") == "slow_down":
                wait += 5
                continue
            if "access_token" not in reply:
                raise SignInProblem(_explain(reply))
            claims = _claims(reply.get("id_token"))
            names = {
                str(claims.get(k, "")).casefold()
                for k in ("preferred_username", "email", "upn")
            }
            if address.casefold() not in names:
                raise SignInProblem(
                    "You signed in with a different account. Nothing was saved"
                )
            if not reply.get("refresh_token"):
                raise SignInProblem("Microsoft didn't allow a saved sign-in")
            return reply["refresh_token"]
    raise SignInProblem("The code expired. Start again for a new one")


def _state():
    return Path(os.environ["AUDIT_DB"]).with_name("microsoft-signin.json")


def _seed():
    return hashlib.sha256(os.environ["MAIL_SECRET"].encode()).hexdigest()


def _saved():
    """The newest renewed sign-in, unless the user has signed in again since."""
    try:
        data = json.loads(_state().read_text())
        if data["seed"] == _seed():
            return vault.unlock(data["secret"], vault.current_key(), os.environ)
    except (OSError, KeyError, TypeError, ValueError):
        pass
    return None


def _remember(refresh):
    path = _state()
    secret = vault.lock(refresh, vault.current_key(), os.environ)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as tmp:
        json.dump(dict(seed=_seed(), secret=secret), tmp)
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(tmp.name, path)


def _token(client, fresh=False, scope=SCOPE):
    from . import mail

    seed = _seed()
    value, until = _access.get((seed, scope), ("", 0))
    if value and not fresh and time.monotonic() < until:
        return value
    original = mail.credentials()[1]
    reply = {}
    for refresh in dict.fromkeys([_saved() or original, original]):
        reply = _post(
            client,
            os.environ["MS_TENANT"],
            "token",
            dict(
                client_id=os.environ["MS_CLIENT_ID"],
                grant_type="refresh_token",
                refresh_token=refresh,
                scope=scope,
            ),
        )
        if "access_token" in reply:
            break
        # Missing approval looks like an ended sign-in, but signing in again won't fix it.
        consent = "AADSTS65001" in str(reply.get("error_description", ""))
        ended = reply.get("error") in ("invalid_grant", "interaction_required")
        if consent or not ended:
            raise ValueError(_explain(reply))
    else:
        raise ValueError(f"Your Microsoft sign-in has ended. {AGAIN}")
    life = max(int(reply.get("expires_in", 0)) - 300, 0)
    _access[seed, scope] = (reply["access_token"], time.monotonic() + life)
    if reply.get("refresh_token"):
        _remember(reply["refresh_token"])
    return reply["access_token"]


# --- Requests


def _get(path, params=None, *, raw=False, limit=MAX_JSON, prefer=(), scope=SCOPE):
    url = path if path.startswith(GRAPH + "/") else f"{GRAPH}/me/{path}"
    fresh = waited = False
    with _http() as client:
        while True:
            headers = {
                "Authorization": "Bearer " + _token(client, fresh, scope),
                "Prefer": ", ".join(['IdType="ImmutableId"', *prefer]),
            }
            try:
                with client.stream("GET", url, params=params, headers=headers) as reply:
                    code = reply.status_code
                    if code == 200:
                        data = bytearray()
                        for chunk in reply.iter_bytes():
                            data += chunk
                            if len(data) > limit:
                                raise ValueError(
                                    "Microsoft's reply is over the size limit"
                                )
                        return bytes(data) if raw else json.loads(data)
                    delay = reply.headers.get("Retry-After", "2")
            except httpx.HTTPError:
                raise ValueError("Could not reach Microsoft mail") from None
            if code == 401 and not fresh:
                fresh = True
                continue
            if code in (429, 503, 504) and not waited:
                waited = True
                time.sleep(min(int(delay) if delay.isdigit() else 2, 10))
                continue
            raise ValueError(
                {
                    401: f"Your Microsoft sign-in has ended. {AGAIN}",
                    403: "Microsoft refused access. Check the app's approved permissions in Microsoft Entra",
                    404: "That item no longer exists",
                    429: "Microsoft is limiting requests. Try again in a few minutes",
                }.get(code, f"Microsoft mail request failed ({code})")
            )


def _pages(path, params, **options):
    page = _get(path, params, **options)
    while True:
        yield from page["value"]
        link = page.get("@odata.nextLink")
        if not link:
            return
        if not link.startswith(GRAPH + "/"):
            raise ValueError("Unexpected address in Microsoft's reply")
        page = _get(link, **options)


def _path(message_id, extra=""):
    if not re.fullmatch(r"[A-Za-z0-9_=+/-]{8,1024}", message_id or ""):
        raise ValueError(
            "Invalid message_id; use an ID returned by list_messages or search_messages"
        )
    return "messages/" + quote(message_id, safe="") + extra


# --- Folders


def _folders():
    rows = []
    queue = [("mailFolders", "", 0)]
    fields = "id,displayName,childFolderCount,totalItemCount,unreadItemCount"
    while queue:
        path, prefix, depth = queue.pop(0)
        for item in _pages(path, {"$top": 100, "$select": fields}):
            row = dict(item, name=prefix + item["displayName"])
            rows.append(row)
            if len(rows) > 500:
                raise ValueError("This mailbox has more than 500 folders")
            if row.get("childFolderCount") and depth < 5:
                child = f"mailFolders/{quote(row['id'], safe='')}/childFolders"
                queue.append((child, row["name"] + "/", depth + 1))
    return rows


def _folder(name):
    key = (name or "").casefold()
    if key in WELL_KNOWN:
        return WELL_KNOWN[key]
    matches = [f["id"] for f in _folders() if f["name"].casefold() == key]
    if len(matches) > 1:
        raise ValueError("More than one folder has that name")
    if matches:
        return quote(matches[0], safe="")
    if key in ALIASES:
        return ALIASES[key]
    raise ValueError("Folder not found; use a name from list_folders")


def list_folders():
    roles = {}
    for known, role in ROLES.items():
        try:
            roles[_get(f"mailFolders/{known}", {"$select": "id"})["id"]] = role
        except ValueError as exc:
            if "no longer exists" not in str(exc):
                raise
    return {
        "folders": [
            {
                "name": f["name"],
                "flags": ["\\" + roles[f["id"]]] if f["id"] in roles else [],
            }
            for f in _folders()
        ]
    }


def get_folder_stats(folder):
    fields = {"$select": "totalItemCount,unreadItemCount"}
    data = _get(f"mailFolders/{_folder(folder)}", fields)
    return {
        "folder": folder,
        "messages": data["totalItemCount"],
        "unseen": data["unreadItemCount"],
    }


# --- Messages


def _clean(value):
    return re.sub(r"[\x00-\x1f\x7f]+", " ", str(value or ""))


def _people(values):
    pairs = [(v or {}).get("emailAddress") or {} for v in values]
    return ", ".join(
        formataddr((_clean(p.get("name")), _clean(p.get("address"))))
        if _clean(p.get("address")).isascii()
        else _clean(p.get("name"))
        for p in pairs
        if p
    )


def _names(values):
    """Readable form for results, with names left unencoded."""
    out = []
    for v in values:
        p = (v or {}).get("emailAddress") or {}
        name, address = _clean(p.get("name")), _clean(p.get("address"))
        out.append(f"{name} <{address}>" if name and name != address else address)
    return ", ".join(x for x in out if x)


def _date(item):
    value = item.get("sentDateTime") or item.get("receivedDateTime")
    try:
        return format_datetime(datetime.fromisoformat(value))
    except (TypeError, ValueError):
        return ""


def _row(item):
    flagged = (item.get("flag") or {}).get("flagStatus") == "flagged"
    return {
        "internet_id": _clean(item.get("internetMessageId")).strip(),
        "newsletter": None,
        "starred": flagged or item.get("importance") == "high",
        "answered": None,
        "message_id": item["id"],
        "from": _names([item.get("from")]),
        "to": _names(item.get("toRecipients") or []),
        "subject": _clean(item.get("subject")),
        "date": _date(item),
        "seen": item.get("isRead"),
    }


def _words(value, field=""):
    """Plain words only, so a query can't add its own search operators."""
    from . import mail

    mail.search_criteria(value)
    words = [w.strip("+-.") for w in re.findall(r"[\w.@+-]+", value.lower())]
    words = [field + w for w in words if w]
    if not words:
        raise ValueError("Search for at least one word or number")
    return words


def _listed(folder, limit, conditions):
    params = {
        "$top": limit,
        "$select": ROW,
        "$orderby": "receivedDateTime desc",
        "$count": "true",
    }
    if conditions:
        if not any(c.startswith("receivedDateTime") for c in conditions):
            conditions = ["receivedDateTime ge 1900-01-01T00:00:00Z", *conditions]
        params["$filter"] = " and ".join(conditions)
    page = _get(f"mailFolders/{_folder(folder)}/messages", params)
    rows = page["value"][:limit]
    total = page.get("@odata.count")
    more = total > limit if total is not None else "@odata.nextLink" in page
    return [_row(r) for r in rows], total, more, False


def _searched(folder, limit, words, keep):
    """Microsoft can't combine search with filters, so filter recent matches here."""
    params = {"$top": 50, "$select": ROW, "$search": '"' + " AND ".join(words) + '"'}
    found, seen, partial = [], 0, False
    for item in _pages(f"mailFolders/{_folder(folder)}/messages", params):
        if seen == SCAN:
            partial = True
            break
        seen += 1
        if keep(item):
            found.append(_row(item))
    total = None if partial else len(found)
    return found[:limit], total, partial or len(found) > limit, partial


def find_messages(folder, limit, query=None, unread_only=False):
    if not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100")
    if query is None:
        conditions = ["isRead eq false"] if unread_only else []
        rows, total, more, _ = _listed(folder, limit, conditions)
    else:
        rows, total, more, _ = _searched(
            folder,
            limit,
            _words(query),
            lambda m: not (unread_only and m.get("isRead")),
        )
    return {"messages": rows, "total_matches": total, "truncated": more}


def search(folder, terms, since, before, unread_only, flagged_only, attached, limit):
    start = (
        datetime.fromisoformat(since).replace(tzinfo=timezone.utc) if since else None
    )
    end = (
        datetime.fromisoformat(before).replace(tzinfo=timezone.utc) if before else None
    )
    words = [
        w for field, value in terms if value is not None for w in _words(value, field)
    ]
    if not words:
        conditions = []
        for op, day in (("ge", start), ("lt", end)):
            if day:
                conditions.append(f"receivedDateTime {op} {day:%Y-%m-%dT%H:%M:%SZ}")
        if unread_only:
            conditions.append("isRead eq false")
        if flagged_only:
            conditions.append("flag/flagStatus eq 'flagged'")
        if attached is not None:
            conditions.append(f"hasAttachments eq {str(attached).lower()}")
        rows, total, more, partial = _listed(folder, limit, conditions)
    else:
        # Search dates follow the mailbox's time zone. Widen by a day, then check exactly.
        day = timedelta(days=1)
        if start:
            words.append(f"received>={start - day:%Y-%m-%d}")
        if end:
            words.append(f"received<={end + day:%Y-%m-%d}")

        def keep(m):
            got = datetime.fromisoformat(m["receivedDateTime"])
            return not (
                (start and got < start)
                or (end and got >= end)
                or (unread_only and m.get("isRead"))
                or (
                    flagged_only
                    and (m.get("flag") or {}).get("flagStatus") != "flagged"
                )
                or (attached is not None and bool(m.get("hasAttachments")) != attached)
            )

        rows, total, more, partial = _searched(folder, limit, words, keep)
    return {
        "messages": rows,
        "total_matches": total,
        "truncated": more,
        "scan_truncated": partial,
    }


def get_thread(message_id, limit):
    seed = _get(_path(message_id), {"$select": ROW + ",conversationId,parentFolderId"})
    conversation = seed["conversationId"].replace("'", "''")
    page = _get(
        f"mailFolders/{quote(seed['parentFolderId'], safe='')}/messages",
        {"$top": 100, "$select": ROW, "$filter": f"conversationId eq '{conversation}'"},
    )
    rows = {m["id"]: m for m in page["value"]}
    rows.pop(seed["id"], None)
    newest = sorted(rows.values(), key=lambda m: m["receivedDateTime"], reverse=True)
    chosen = sorted([seed, *newest[: limit - 1]], key=lambda m: m["receivedDateTime"])
    keys = ("from", "to", "subject", "date", "message_id", "seen")
    return {
        "messages": [{k: _row(m)[k] for k in keys} for m in chosen],
        "truncated": "@odata.nextLink" in page or len(newest) > limit - 1,
    }


def _body(message_id):
    fields = "id,isDraft,subject,from,toRecipients,ccRecipients,bccRecipients,replyTo,sentDateTime,receivedDateTime,internetMessageId,internetMessageHeaders,body,hasAttachments"
    return _get(_path(message_id), {"$select": fields})


def body_message(message_id):
    item = _body(message_id)
    msg = EmailMessage()
    known = {
        h["name"].casefold(): h["value"]
        for h in item.get("internetMessageHeaders") or []
    }
    for key, value in {
        "From": _people([item.get("from")]),
        "To": _people(item.get("toRecipients") or []),
        "Cc": _people(item.get("ccRecipients") or []),
        "Bcc": _people(item.get("bccRecipients") or []),
        "Reply-To": _people(item.get("replyTo") or []),
        "Subject": item.get("subject"),
        "Date": _date(item),
        "Message-ID": item.get("internetMessageId"),
        "In-Reply-To": known.get("in-reply-to"),
        "References": known.get("references"),
    }.items():
        if _clean(value).strip():
            msg[key] = _clean(value).strip()
    body = item.get("body") or {}
    kind = "html" if body.get("contentType") == "html" else "plain"
    msg.set_content(body.get("content") or "", subtype=kind)
    if item.get("hasAttachments"):
        for part in _attachments(message_id):
            if not part.get("isInline"):
                msg.add_attachment(
                    b"",
                    maintype="application",
                    subtype="octet-stream",
                    filename=_filename(part),
                )
    return msg


def draft_message(message_id):
    if not _get(_path(message_id), {"$select": "isDraft"}).get("isDraft"):
        raise ValueError("Expected a mailbox Drafts message ID")
    return body_message(message_id)


def html(message_id):
    body = _body(message_id).get("body") or {}
    if body.get("contentType") != "html":
        raise ValueError("No HTML body")
    return body["content"]


def _filename(part):
    name = re.split(r"[/\\]", _clean(part.get("name")))[-1]
    return "".join(c for c in name if c.isprintable()).strip(" .")[:255] or "unnamed"


def _attachments(message_id):
    fields = {"$select": "id,name,contentType,size,isInline"}
    return list(_pages(_path(message_id, "/attachments"), fields))


def list_attachments(message_id):
    return {
        "attachments": [
            {
                "attachment_id": p["id"],
                "filename": _filename(p),
                "mime": (p.get("contentType") or "application/octet-stream").lower(),
                "encoded_bytes": p.get("size", 0),
            }
            for p in _attachments(message_id)
        ]
    }


def attachment(message_id, attachment_id, limit):
    for part in _attachments(message_id):
        if part["id"] == attachment_id:
            if "referenceAttachment" in part.get("@odata.type", ""):
                raise ValueError("This attachment is a link to a cloud file")
            path = f"/attachments/{quote(attachment_id, safe='')}/$value"
            data = _get(_path(message_id, path), raw=True, limit=limit)
            mime = (part.get("contentType") or "application/octet-stream").lower()
            return _filename(part), mime, data
    raise ValueError("Unknown attachment_id")


# --- Drafts


class Refused(ValueError):
    """Microsoft clearly said no, so nothing was created."""


def ready(raw):
    """Check size and permission before the draft is marked as being saved."""
    if len(base64.b64encode(raw)) > MAX_DRAFT:
        raise ValueError(
            "Microsoft drafts can hold about 2 MB of attachments here. Use smaller files, or add them in Outlook"
        )
    with _http() as client:
        _token(client, scope=WRITE)


def save_draft(raw):
    """Create one draft. Never retried, except when Microsoft rejects the sign-in outright."""
    body = base64.b64encode(raw)
    with _http() as client:
        for fresh in (False, True):
            headers = {
                "Authorization": "Bearer " + _token(client, fresh, WRITE),
                "Content-Type": "text/plain",
                "Prefer": 'IdType="ImmutableId"',
            }
            reply = client.post(f"{GRAPH}/me/messages", content=body, headers=headers)
            if reply.status_code != 401:
                break
    if reply.status_code == 201:
        return reply.json()["id"]
    if reply.status_code in (400, 401, 403, 413, 429):
        raise Refused(
            {
                401: f"Your Microsoft sign-in has ended. {AGAIN}",
                403: "Microsoft refused to save it. The app needs approved Mail.ReadWrite permission",
                413: "Microsoft says this draft is too large",
                429: "Microsoft is limiting requests. Try again in a few minutes",
            }.get(reply.status_code, "Microsoft couldn't read this draft")
        )
    raise RuntimeError("Draft save not confirmed")


def _letters(markup):
    """Visible letters and digits only, because Outlook rewrites the markup around them."""
    from html import unescape

    markup = re.sub(r"(?is)<(head|style)\b.*?</\1>", "", markup)
    return "".join(c for c in unescape(re.sub(r"<[^>]*>", "", markup)) if c.isalnum())


def verify_draft(message_id, msg):
    """Read the saved draft back and compare it with what was sent."""

    def people(values):
        rows = [(v or {}).get("emailAddress") or {} for v in values or []]
        return sorted(str(p.get("address", "")).casefold() for p in rows)

    def wanted(key):
        return sorted(
            a.addr_spec.casefold()
            for header in msg.get_all(key, [])
            for a in header.addresses
        )

    item = _body(message_id)
    body = item.get("body") or {}
    rich = msg.get_body(("html",))
    sent = rich or msg.get_body(("plain",))
    ours, saved = sent.get_content(), body.get("content") or ""
    if rich:
        ours, saved = _letters(ours), _letters(saved)
    else:
        ours, saved = ("".join(c for c in t if c.isalnum()) for t in (ours, saved))
    files = sorted(
        hashlib.sha256(p.get_payload(decode=True)).hexdigest()
        for p in msg.walk()
        if p.get_filename()
    )
    stored = []
    if files or item.get("hasAttachments"):
        for part in _attachments(message_id):
            path = f"/attachments/{quote(part['id'], safe='')}/$value"
            data = _get(_path(message_id, path), raw=True)
            stored.append(hashlib.sha256(data).hexdigest())
    if (
        not item.get("isDraft")
        or _clean(item.get("subject")) != _clean(msg["Subject"])
        or people(item.get("toRecipients")) != wanted("To")
        or people(item.get("ccRecipients")) != wanted("Cc")
        or people(item.get("bccRecipients")) != wanted("Bcc")
        or (body.get("contentType") == "html") != bool(rich)
        or ours != saved
        or files != sorted(stored)
    ):
        raise ValueError("Draft contents not verified")
    return message_id


# --- Calendar

ANSWERS = {
    "accepted": "accepted",
    "declined": "declined",
    "tentativelyAccepted": "tentative",
    "notResponded": "no reply",
    "organizer": "organizer",
}


def _when(value):
    """Times are requested in UTC, and Microsoft returns them without saying so."""
    text = re.sub(r"\.\d+", "", value["dateTime"]).rstrip("Z")
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


def _event(item, zone):
    day = bool(item.get("isAllDay"))
    if day:
        start = _when(item["start"]).date()
        end = max(_when(item["end"]).date() - timedelta(days=1), start)
    else:
        start = _when(item["start"]).astimezone(zone)
        end = _when(item["end"]).astimezone(zone)
    answer = (item.get("responseStatus") or {}).get("response") or "none"
    free = item.get("showAs") in ("free", "workingElsewhere")
    return dict(
        title=_clean(item.get("subject"))[:500] or "(no title)",
        start=start.isoformat(),
        end=end.isoformat(),
        weekday=start.strftime("%A"),
        all_day=day,
        location=_clean((item.get("location") or {}).get("displayName"))[:500],
        repeats=item.get("type") in ("occurrence", "exception", "seriesMaster"),
        busy=not free and answer != "declined",
        my_response=ANSWERS.get(answer),
    )


class Calendar:
    """Calendar reads use their own permission, so mail keeps working without it."""

    FIELDS = (
        "id,subject,start,end,isAllDay,location,showAs,type,isCancelled,responseStatus"
    )
    UTC = 'outlook.timezone="UTC"'

    @staticmethod
    def calendars():
        fields = {"$top": 100, "$select": "id,name,isDefaultCalendar"}
        return [
            dict(
                id=c["id"],
                name=_clean(c["name"]),
                primary=bool(c.get("isDefaultCalendar")),
            )
            for c in _pages("calendars", fields, scope=CALENDAR)
        ]

    @classmethod
    def events(cls, chosen, window):
        zone = ZoneInfo(window["timezone"])
        first, last = window["first"].isoformat(), window["last"].isoformat()
        day = timedelta(days=1)
        params = {
            "startDateTime": f"{window['start'] - day:%Y-%m-%dT%H:%M:%SZ}",
            "endDateTime": f"{window['end'] + day:%Y-%m-%dT%H:%M:%SZ}",
            "$top": 100,
            "$select": cls.FIELDS,
        }
        rows, skipped = [], 0
        for calendar in chosen:
            path = f"calendars/{quote(calendar['id'], safe='')}/calendarView"
            for item in _pages(path, params, scope=CALENDAR, prefer=(cls.UTC,)):
                if item.get("isCancelled"):
                    continue
                if len(rows) >= 2000:
                    raise ValueError("Too many events. Ask for fewer days")
                try:
                    row = _event(item, zone)
                    if row["all_day"]:
                        wanted = row["start"] < last and row["end"] >= first
                    else:
                        begins, ends = _when(item["start"]), _when(item["end"])
                        wanted = begins < window["end"] and (
                            ends > window["start"] or begins >= window["start"]
                        )
                except (KeyError, TypeError, ValueError):
                    skipped += 1
                    continue
                if wanted:
                    rows.append(
                        dict(event_id=item["id"], calendar=calendar["name"], **row)
                    )
        return rows, skipped

    @staticmethod
    def occurrence_day(event_id):
        return "2000-01-01"  # Microsoft's IDs already name one occurrence.

    @classmethod
    def event(cls, event_id, window):
        if not re.fullmatch(r"[A-Za-z0-9_=+/.-]{8,1024}", event_id or ""):
            raise ValueError("Invalid event_id; use one returned by list_events")
        item = _get(
            "events/" + quote(event_id, safe=""),
            {"$select": cls.FIELDS + ",body,organizer,attendees,onlineMeeting"},
            scope=CALENDAR,
            prefer=(cls.UTC, 'outlook.body-content-type="text"'),
        )
        people = []
        for p in (item.get("attendees") or [])[:200]:
            who = p.get("emailAddress") or {}
            answer = (p.get("status") or {}).get("response")
            people.append(
                dict(
                    name=_clean(who.get("name"))[:200],
                    email=_clean(who.get("address"))[:320],
                    response=ANSWERS.get(answer, "no reply"),
                )
            )
        return dict(
            event_id=event_id,
            **_event(item, ZoneInfo(window["timezone"])),
            notes=str((item.get("body") or {}).get("content") or "").strip()[:20_000],
            link=_clean((item.get("onlineMeeting") or {}).get("joinUrl"))[:2000],
            organizer=_names([item.get("organizer")]),
            attendees=people,
        )
