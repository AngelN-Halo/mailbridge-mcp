"""Read-only CalDAV. Only sends lookup requests, and only to the provider's own servers."""

import base64
import json
import os
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from datetime import timedelta
from pathlib import Path
from urllib.parse import quote, unquote, urljoin, urlsplit
from xml.sax.saxutils import escape

import httpx

from . import mail

DAV = "{DAV:}"
CAL = "{urn:ietf:params:xml:ns:caldav}"
NAMES = 'xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"'
PROPS = (
    f'<?xml version="1.0"?><d:propfind {NAMES}><d:prop>'
    "<d:current-user-principal/><c:calendar-home-set/><d:resourcetype/>"
    "<d:displayname/><c:supported-calendar-component-set/>"
    "</d:prop></d:propfind>"
)
MAX_BYTES = 10_000_000
BAD_ID = "Invalid event_id; use one returned by list_events"
_found = {}


def _http():
    return httpx.Client(timeout=30, follow_redirects=False, trust_env=False)


def _place():
    """Where this provider keeps calendars, and which servers may see the sign-in."""
    provider = os.environ.get("MAIL_PROVIDER", "yahoo")
    if provider == "yahoo":
        return "https://caldav.calendar.yahoo.com/", "calendar.yahoo.com"
    if provider == "icloud":
        return "https://caldav.icloud.com/", "icloud.com"
    if provider == "gmail":
        user = quote(os.environ["MAIL_ADDRESS"], safe="@")
        return f"https://www.google.com/calendar/dav/{user}/events/", "www.google.com"
    if provider == "mailinabox":
        host = os.environ["MAIL_HOST"]
        return f"https://{host}/.well-known/caldav", host
    raise ValueError("Calendars aren't available for this provider yet")


def _check(url, allowed):
    parts = urlsplit(url)
    host = parts.hostname or ""
    if (
        parts.scheme != "https"
        or parts.port not in (None, 443)
        or parts.username
        or not (host == allowed or host.endswith("." + allowed))
    ):
        raise ValueError("The calendar server pointed somewhere unexpected")


def _ask(method, url, body=None, depth="0"):
    _, allowed = _place()
    headers = {"Depth": depth, "Content-Type": "application/xml; charset=utf-8"}
    with _http() as client:
        for _ in range(6):
            _check(url, allowed)
            try:
                with client.stream(
                    method, url, content=body, headers=headers, auth=mail.credentials()
                ) as reply:
                    if reply.status_code in (301, 302, 307, 308):
                        url = urljoin(url, reply.headers.get("Location", ""))
                        continue
                    if reply.status_code in (401, 403):
                        raise ValueError(
                            "The calendar server refused this sign-in. Check that the account has a calendar and that its password allows calendar access"
                        )
                    if reply.status_code not in (200, 207):
                        raise ValueError(
                            f"The calendar request failed ({reply.status_code})"
                        )
                    data = bytearray()
                    for chunk in reply.iter_bytes():
                        data += chunk
                        if len(data) > MAX_BYTES:
                            raise ValueError("Too many events. Ask for fewer days")
                    return bytes(data), url
            except httpx.HTTPError:
                raise ValueError("Could not reach the calendar server") from None
    raise ValueError("Too many redirects from the calendar server")


def _xml(data):
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise ValueError("Unexpected calendar response")
    try:
        return ET.fromstring(data)
    except ET.ParseError:
        raise ValueError("Unexpected calendar response") from None


def _link(root, name):
    node = root.find(f".//{name}/{DAV}href")
    return node.text.strip() if node is not None and node.text else None


def calendars():
    from .providers import settings

    key = settings().binding
    until, rows = _found.get(key, (0, []))
    if time.monotonic() < until:
        return rows
    url, _ = _place()
    if os.environ.get("MAIL_PROVIDER") == "gmail":
        data, base = _ask("PROPFIND", url, PROPS)
        _xml(data)
        rows = [dict(id=base, name="Primary", primary=True)]
    else:
        for name in (DAV + "current-user-principal", CAL + "calendar-home-set"):
            data, base = _ask("PROPFIND", url, PROPS)
            link = _link(_xml(data), name)
            if not link:
                raise ValueError("No calendar found for this account")
            url = urljoin(base, link)
        data, base = _ask("PROPFIND", url, PROPS, "1")
        rows = []
        for item in _xml(data).iter(DAV + "response"):
            if item.find(f".//{DAV}resourcetype/{CAL}calendar") is None:
                continue
            path = f".//{CAL}supported-calendar-component-set/{CAL}comp"
            kinds = {c.get("name") for c in item.iterfind(path)}
            if kinds and "VEVENT" not in kinds:
                continue
            where = urljoin(base, item.findtext(DAV + "href", "").strip())
            last = unquote(where.rstrip("/").rsplit("/", 1)[-1])
            name = item.findtext(f".//{DAV}displayname") or last
            rows.append(dict(id=where, name=name, primary=False))
    _found[key] = (time.monotonic() + 600, rows)
    return rows


def _read(items, window, occurrence=None):
    """Parse invitations in a separate locked-down process."""
    job = dict(
        items=items,
        start=window["start"].isoformat(),
        end=window["end"].isoformat(),
        first=window["first"].isoformat(),
        last=window["last"].isoformat(),
        timezone=window["timezone"],
        me=os.environ["MAIL_ADDRESS"],
        occurrence=occurrence,
    )
    worker = Path(__file__).resolve().with_name("_events.py")
    try:
        result = subprocess.run(
            [sys.executable, "-I", "-B", str(worker)],
            input=json.dumps(job).encode(),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=15,
            cwd="/",
            env={},
            close_fds=True,
            start_new_session=True,
        )
        return json.loads(result.stdout)
    except (subprocess.SubprocessError, OSError, ValueError):
        raise ValueError("Couldn't read these events. Ask for fewer days") from None


def events(chosen, window):
    # Servers differ on all-day events and time zones. Ask wider, then check exactly.
    day = timedelta(days=1)
    first, last = window["start"] - day, window["end"] + day
    query = (
        f'<?xml version="1.0"?><c:calendar-query {NAMES}>'
        "<d:prop><c:calendar-data/></d:prop>"
        '<c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT">'
        f'<c:time-range start="{first:%Y%m%dT%H%M%SZ}" end="{last:%Y%m%dT%H%M%SZ}"/>'
        "</c:comp-filter></c:comp-filter></c:filter></c:calendar-query>"
    )
    items, places = [], []
    for calendar in chosen:
        data, base = _ask("REPORT", calendar["id"], query, "1")
        for item in _xml(data).iter(DAV + "response"):
            text = item.findtext(f".//{CAL}calendar-data")
            if text:
                where = urljoin(base, item.findtext(DAV + "href", "").strip())
                items.append(dict(key=len(places), ics=text))
                places.append((calendar, where))
    result = _read(items, window) if items else dict(events=[], skipped=0)
    rows = []
    for row in result["events"]:
        calendar, where = places[row.pop("key")]
        event_id = _encode(calendar["id"], where, row.pop("occurrence"))
        rows.append(dict(event_id=event_id, calendar=calendar["name"], **row))
    return rows, result["skipped"]


def _encode(*parts):
    data = json.dumps(parts, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _decode(event_id):
    try:
        if len(event_id) > 4096:
            raise ValueError
        raw = base64.urlsafe_b64decode(event_id + "=" * (-len(event_id) % 4))
        home, where, occurrence = json.loads(raw)
        if not all(isinstance(x, str) and x for x in (home, where, occurrence)):
            raise ValueError
        return home, where, occurrence
    except (ValueError, TypeError):
        raise ValueError(BAD_ID) from None


def occurrence_day(event_id):
    """The date inside an event ID, so its repeats can be expanded far enough."""
    text = _decode(event_id)[2].replace("-", "")[:8]
    try:
        return time.strftime("%Y-%m-%d", time.strptime(text, "%Y%m%d"))
    except ValueError:
        raise ValueError(BAD_ID) from None


def event(event_id, window):
    home, where, occurrence = _decode(event_id)
    calendar = next((c for c in calendars() if c["id"] == home), None)
    inside, folder = urlsplit(where), urlsplit(home)
    path = unquote(inside.path)
    if (
        not calendar
        or inside[:2] != folder[:2]
        or inside.query
        or not path.startswith(unquote(folder.path).rstrip("/") + "/")
        or {".", ".."} & set(path.split("/"))
    ):
        raise ValueError(BAD_ID)
    # Yahoo refuses a plain GET for some events, but every server must support this.
    query = (
        f'<?xml version="1.0"?><c:calendar-multiget {NAMES}>'
        "<d:prop><c:calendar-data/></d:prop>"
        f"<d:href>{escape(inside.path)}</d:href></c:calendar-multiget>"
    )
    data, _ = _ask("REPORT", home, query, "1")
    text = _xml(data).findtext(f".//{CAL}calendar-data")
    items = [dict(key=0, ics=text)] if text else []
    rows = _read(items, window, occurrence)["events"] if items else []
    if not rows:
        raise ValueError("That event no longer exists")
    row = rows[0]
    del row["key"], row["occurrence"]
    return dict(event_id=event_id, calendar=calendar["name"], **row)
