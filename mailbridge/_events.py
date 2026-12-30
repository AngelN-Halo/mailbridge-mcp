"""One-shot calendar reader. Parses untrusted invitations without network access."""

import json
import re
import resource
import signal
import sys
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

MAX_INPUT = 20_000_000
MAX_STEPS = 50_000


def clean(value, limit=500):
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]+", " ", str(value or ""))
    return text.strip()[:limit]


def as_list(value):
    return value if isinstance(value, list) else [] if value is None else [value]


def is_day(value):
    return not isinstance(value, datetime)


def zoned(value, zone):
    """Floating times follow the user's own time zone."""
    if is_day(value) or value.tzinfo:
        return value
    return value.replace(tzinfo=zone)


def identity(value):
    if is_day(value):
        return value.isoformat()
    return value.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def span(event, zone):
    start = zoned(event["DTSTART"].dt, zone)
    if "DTEND" in event:
        end = zoned(event["DTEND"].dt, zone)
    elif "DURATION" in event:
        end = start + event["DURATION"].dt
    else:
        end = start + timedelta(days=1) if is_day(start) else start
    if is_day(start) != is_day(end):
        raise ValueError
    if is_day(start):
        return start, max(end - start, timedelta(days=1))
    length = end.astimezone(timezone.utc) - start.astimezone(timezone.utc)
    return start, max(length, timedelta(0))


def listed(event, key, zone):
    for group in as_list(event.get(key)):
        for item in getattr(group, "dts", []):
            value = item.dt[0] if isinstance(item.dt, tuple) else item.dt
            yield zoned(value, zone)


def starts(event, start, last, zone):
    """Every start of a repeating event up to the end of the requested window."""
    from dateutil.rrule import rrulestr

    day = is_day(start)
    naive = datetime.combine(start, time()) if day else start.replace(tzinfo=None)
    tz = None if day else start.tzinfo

    def real(value):
        return value.date() if day else value.replace(tzinfo=tz)

    found = {identity(start): start}
    steps = 0
    for rule in as_list(event.get("RRULE")):
        text = rule.to_ical().decode()
        until = as_list(rule.get("UNTIL"))
        text = ";".join(
            p for p in text.split(";") if not p.upper().startswith("UNTIL=")
        )
        stop = None
        if until:
            stop = until[0]
            if is_day(stop):
                stop = datetime.combine(stop, time.max)
            elif stop.tzinfo and tz:
                stop = stop.astimezone(tz).replace(tzinfo=None)
            else:
                stop = stop.replace(tzinfo=None)
        for value in rrulestr(text, dtstart=naive):
            steps += 1
            if steps > MAX_STEPS:
                raise ValueError
            if stop and value > stop:
                break
            current = real(value)
            if (current if day else current.astimezone(timezone.utc)) >= last:
                break
            found[identity(current)] = current
    for value in listed(event, "RDATE", zone):
        if is_day(value) == day:
            found[identity(value)] = value
    for value in listed(event, "EXDATE", zone):
        found.pop(identity(value), None)
        if is_day(value) and not day:
            for key, current in list(found.items()):
                if current.date() == value:
                    del found[key]
    return found


def response(attendee):
    value = str(attendee.params.get("PARTSTAT", "")).lower()
    return {"needs-action": "no reply", "": "no reply"}.get(value, clean(value, 30))


def address(value):
    return re.sub(r"(?i)^mailto:", "", clean(value, 320))


def describe(event, start, length, occurrence, repeats, job, zone):
    day = is_day(start)
    if day:
        begins, ends = start, start + length - timedelta(days=1)
    else:
        begins = start.astimezone(zone)
        ends = (start.astimezone(timezone.utc) + length).astimezone(zone)
    people = as_list(event.get("ATTENDEE"))
    mine = [a for a in people if address(a).casefold() == job["me"].casefold()]
    declined = any(response(a) == "declined" for a in mine)
    shown = str(event.get("TRANSP", "OPAQUE")).upper() != "TRANSPARENT"
    row = dict(
        occurrence=occurrence,
        title=clean(event.get("SUMMARY")) or "(no title)",
        start=begins.isoformat(),
        end=ends.isoformat(),
        weekday=begins.strftime("%A"),
        all_day=day,
        location=clean(event.get("LOCATION")),
        repeats=repeats,
        busy=shown and not declined,
        my_response=response(mine[0]) if mine else None,
    )
    if job.get("occurrence"):
        organizer = event.get("ORGANIZER")
        row.update(
            notes=clean(event.get("DESCRIPTION"), 20_000),
            link=clean(event.get("URL"), 2000),
            organizer=address(organizer) if organizer else "",
            attendees=[
                dict(
                    name=clean(a.params.get("CN"), 200),
                    email=address(a),
                    response=response(a),
                )
                for a in people[:200]
            ],
        )
    return row


def read(text, job, zone):
    from icalendar import Calendar

    first = datetime.fromisoformat(job["start"])
    last = datetime.fromisoformat(job["end"])
    first_day = date.fromisoformat(job["first"])
    last_day = date.fromisoformat(job["last"])
    masters, changed = {}, {}
    for event in Calendar.from_ical(text).walk("VEVENT"):
        uid = str(event.get("UID", ""))
        if "RECURRENCE-ID" in event:
            when = identity(zoned(event["RECURRENCE-ID"].dt, zone))
            changed.setdefault(uid, {})[when] = event
        else:
            masters[uid] = event
    rows = []

    def add(event, start, length, occurrence, repeats):
        if str(event.get("STATUS", "")).upper() == "CANCELLED":
            return
        if job.get("occurrence"):
            wanted = occurrence == job["occurrence"]
        elif is_day(start):
            wanted = start < last_day and start + length > first_day
        else:
            begins = start.astimezone(timezone.utc)
            wanted = begins < last and (begins + length > first or begins >= first)
        if wanted:
            rows.append(describe(event, start, length, occurrence, repeats, job, zone))

    for uid, event in masters.items():
        start, length = span(event, zone)
        repeats = "RRULE" in event or "RDATE" in event
        found = {identity(start): start}
        if repeats:
            found = starts(event, start, last_day if is_day(start) else last, zone)
        for occurrence, value in found.items():
            if occurrence not in changed.get(uid, {}):
                add(event, value, length, occurrence, repeats)
    for events in changed.values():
        for occurrence, event in events.items():
            add(event, *span(event, zone), occurrence, True)
    return rows


def stop(*args):
    raise TimeoutError


def main():
    from _extract import restrict

    for key, limit in (
        (resource.RLIMIT_AS, 512 << 20),
        (resource.RLIMIT_CPU, 10),
        (resource.RLIMIT_FSIZE, 0),
        (resource.RLIMIT_CORE, 0),
        (resource.RLIMIT_NOFILE, 64),
        (resource.RLIMIT_NPROC, 0),
    ):
        resource.setrlimit(key, (limit, limit))
    sys.addaudithook(restrict)
    data = sys.stdin.buffer.read(MAX_INPUT + 1)
    if len(data) > MAX_INPUT:
        sys.exit(1)
    job = json.loads(data)
    zone = ZoneInfo(job["timezone"])
    events, skipped = [], 0
    signal.signal(signal.SIGALRM, stop)
    for item in job["items"]:
        try:
            signal.setitimer(signal.ITIMER_REAL, 1)
            rows = read(item["ics"], job, zone)
            signal.setitimer(signal.ITIMER_REAL, 0)
            events.extend(dict(row, key=item["key"]) for row in rows)
        except Exception:
            signal.setitimer(signal.ITIMER_REAL, 0)
            skipped += 1
    sys.stdout.write(json.dumps(dict(events=events, skipped=skipped)))


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    main()
