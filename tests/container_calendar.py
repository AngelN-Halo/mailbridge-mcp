"""Calendar parsing inside the locked-down container, with made-up events."""
import os
from datetime import date, datetime, timezone

from mailbridge import caldav

os.environ.setdefault("MAIL_ADDRESS", "fixture@example.invalid")
text = "\r\n".join(
    [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:x",
        "BEGIN:VEVENT",
        "UID:one",
        "DTSTAMP:20260101T000000Z",
        "DTSTART;TZID=America/Chicago:20261020T090000",
        "DURATION:PT1H",
        "RRULE:FREQ=WEEKLY",
        "SUMMARY:Standup",
        "END:VEVENT",
        "END:VCALENDAR",
        "",
    ]
)
window = dict(
    start=datetime(2026, 11, 3, 6, tzinfo=timezone.utc),
    end=datetime(2026, 11, 4, 6, tzinfo=timezone.utc),
    first=date(2026, 11, 3),
    last=date(2026, 11, 4),
    timezone="America/Chicago",
)
result = caldav._read([dict(key=0, ics=text)], window)
assert result["skipped"] == 0
assert [e["start"] for e in result["events"]] == ["2026-11-03T09:00:00-06:00"]
print("Calendar parsing works in the container")
