"""Fork: a baby's records as calendar events, activity events and pictures, as 1.x showed them.

Plain functions of the engine's records and the time they are given, like ``extras.py``, so they
are testable without Home Assistant. The calendar, the Activity event entity and the latest photo
image read them.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from pybabytracker import (
    DIAPER_DIRTY,
    DIAPER_DRY,
    DIAPER_MIXED,
    DIAPER_WET,
    MEDIA_PHOTO,
    UNIT_OUNCES,
    Baby,
    Diaper,
    DoctorVisit,
    Formula,
    Medication,
    Medicine,
    Nursing,
    OtherFeed,
    Picture,
    Pumped,
    Record,
    Sleep,
    Volume,
    numeric_code,
)

from .extras import is_bath

# Everything but a sleep lasts this long on the calendar.
SHORT = timedelta(minutes=15)
# A sleep with no duration is in progress for this long after it started; an older one was never
# ended, and the calendar shows it as an hour where it started.
IN_PROGRESS = timedelta(hours=24)
NEVER_ENDED = timedelta(hours=1)
# A new record fires an activity event only when it happened this recently, so a phone that
# uploads a week of entries at once doesn't fire a week of events.
ANNOUNCE_WITHIN = timedelta(hours=24)
# How many pictures the latest photo lists in its attributes.
RECENT_PICTURES = 10

FEEDING = "feeding"
DIAPER = "diaper"
SLEEP = "sleep"
BATH = "bath"
DOCTOR = "doctor"
MEDICINE = "medicine"

# The Activity event entity's event types.
SLEEP_START = "sleep_start"
SLEEP_END = "sleep_end"
PHOTO = "photo"
UNDO = "undo"
ACTIVITY_EVENT_TYPES = [FEEDING, DIAPER, SLEEP_START, SLEEP_END, BATH, MEDICINE, PHOTO, UNDO]

_DIAPER_STATUS = {
    DIAPER_WET: "wet",
    DIAPER_DIRTY: "dirty",
    DIAPER_MIXED: "mixed",
    DIAPER_DRY: "dry",
}


def kind(record: Record) -> str | None:
    """Return what a record is, for the calendar and the activity events, or None."""
    if isinstance(record, Nursing | Formula | Pumped | OtherFeed):
        return FEEDING
    if isinstance(record, Diaper):
        return DIAPER
    if isinstance(record, Sleep):
        return SLEEP
    if is_bath(record):
        return BATH
    if isinstance(record, DoctorVisit):
        return DOCTOR
    if isinstance(record, Medication | Medicine):
        return MEDICINE
    return None


def _minutes(value: object) -> int:
    number = numeric_code(value)
    return max(number, 0) if number is not None else 0


def _amount(volume: Volume | None) -> str | None:
    if volume is None or not volume.value:
        return None
    return f"{volume.value:g} {'oz' if volume.unit == UNIT_OUNCES else 'ml'}"


def feeding_type(record: Record) -> str | None:
    """Return the kind of feed a record is: nursing, formula, pumped or solids."""
    if isinstance(record, Nursing):
        return "nursing"
    if isinstance(record, Formula):
        return "formula"
    if isinstance(record, Pumped):
        return "pumped"
    if isinstance(record, OtherFeed):
        return "solids"
    return None


def _medicine(record: Record) -> tuple[str | None, float | None, str | None]:
    """Return a dose's medicine name, amount and unit."""
    if isinstance(record, Medication):
        selection = record.medication_selection or {}
        unit = selection.get("unit")
        return record.medicine_name, record.amount, unit if isinstance(unit, str) else None
    if isinstance(record, Medicine):
        return None, record.amount, None
    return None, None, None


def summary(record: Record) -> str:
    """Return a record's calendar title, as 1.x wrote it."""
    if isinstance(record, Nursing):
        minutes = (_minutes(record.left_duration) + _minutes(record.right_duration)) or _minutes(
            record.both_duration
        )
        return f"Nursing ({minutes} min)" if minutes else "Nursing"
    if isinstance(record, Formula | Pumped):
        label = "Formula" if isinstance(record, Formula) else "Pumped milk"
        amount = _amount(record.volume)
        return f"{label} {amount}" if amount else label
    if isinstance(record, OtherFeed):
        return f"Solids: {record.food_name}" if record.food_name else "Feeding"
    if isinstance(record, Sleep):
        minutes = _minutes(record.duration)
        return f"Sleep ({minutes // 60}h {minutes % 60}m)" if minutes else "Sleep"
    if is_bath(record):
        return "Bath"
    if isinstance(record, DoctorVisit):
        label = "Doctor appointment" if numeric_code(record.is_appointment) else "Doctor visit"
        return f"{label}: {record.symptom}" if record.symptom else label
    if isinstance(record, Medication | Medicine):
        name, dose, unit = _medicine(record)
        label = f"Medicine: {name or 'Unknown'}"
        return f"{label} {dose:g} {unit or ''}".rstrip() if dose else label
    return record.object_type


@dataclass(frozen=True, slots=True)
class LogEvent:
    """One record on the calendar."""

    start: datetime
    end: datetime
    summary: str
    kind: str
    description: str | None
    record_id: str


def log_event(record: Record, now: datetime) -> LogEvent | None:
    """Return a record as a calendar event, or None for a record the calendar doesn't show.

    A sleep lasts as long as it did, and one still running lasts until 15 minutes from now.
    Everything else is a 15-minute event. Diapers aren't on the calendar, as in 1.x.
    """
    what = kind(record)
    start = record.time
    if what is None or what == DIAPER or start is None:
        return None
    title = summary(record)
    length = SHORT
    if isinstance(record, Sleep):
        minutes = _minutes(record.duration)
        if minutes:
            length = timedelta(minutes=minutes)
        elif start > now - IN_PROGRESS:
            # It runs on past now, so the calendar stays on until the next refresh moves it.
            title = "Sleep (in progress)"
            length = max(now - start, timedelta()) + SHORT
        else:
            title = "Sleep (never ended)"
            length = NEVER_ENDED
    return LogEvent(start, start + length, title, what, record.note or None, record.object_id)


def _baby_records(records: Iterable[Record], baby_id: str) -> Iterable[Record]:
    return (
        r
        for r in records
        if r.baby_id == baby_id and r.time is not None and not isinstance(r, Baby)
    )


def events_between(
    records: Iterable[Record], baby_id: str, start: datetime, end: datetime, now: datetime
) -> list[LogEvent]:
    """Return a baby's calendar events that overlap ``start`` to ``end``, oldest first."""
    events = [
        event
        for record in _baby_records(records, baby_id)
        if (event := log_event(record, now)) is not None and event.start < end and event.end > start
    ]
    return sorted(events, key=lambda event: (event.start, event.record_id))


def latest_event_record(records: Iterable[Record], baby_id: str, now: datetime) -> Record | None:
    """Return the newest record of a baby that the calendar shows, up to now."""
    shown = (
        r
        for r in _baby_records(records, baby_id)
        if kind(r) not in (None, DIAPER) and r.time is not None and r.time <= now
    )
    return max(shown, key=lambda r: (r.time, r.object_id), default=None)


@dataclass(frozen=True, slots=True)
class AttachedPicture:
    """A photo attached to one of a baby's records."""

    record: Record
    picture: Picture

    @property
    def file(self) -> str:
        """Return the photo's file on the service."""
        return self.picture.file or ""

    def attributes(self) -> dict[str, Any]:
        """Return what the photo is attached to."""
        time = self.record.time
        return {
            "kind": kind(self.record) or self.record.object_type.lower(),
            "time": time.isoformat() if time is not None else None,
            "note": self.record.note or None,
            "object_type": self.record.object_type,
            "object_id": self.record.object_id,
            "picture_id": self.picture.file_name,
        }


def recent_pictures(
    records: Iterable[Record], baby_id: str, now: datetime, limit: int = RECENT_PICTURES
) -> tuple[AttachedPicture, ...]:
    """Return the photos on a baby's records, newest record first. Videos are left out."""
    mine = sorted(
        (r for r in _baby_records(records, baby_id) if r.time is not None and r.time <= now),
        key=lambda r: (r.time, r.object_id),
        reverse=True,
    )
    found: list[AttachedPicture] = []
    for record in mine:
        for picture in reversed(record.pictures):
            if picture.media_type == MEDIA_PHOTO and picture.file:
                found.append(AttachedPicture(record, picture))
                if len(found) >= limit:
                    return tuple(found)
    return tuple(found)


@dataclass(frozen=True, slots=True)
class Seen:
    """What the Activity event entity last saw of one record."""

    object_type: str
    kind: str | None
    running: bool
    pictures: frozenset[str]


type Snapshot = Mapping[str, Seen]


def snapshot(records: Iterable[Record], baby_id: str) -> dict[str, Seen]:
    """Return what the Activity event entity compares the next refresh with."""
    return {
        r.object_id: Seen(
            r.object_type,
            kind(r),
            isinstance(r, Sleep) and r.is_running,
            frozenset(p.file_name for p in r.pictures if p.media_type == MEDIA_PHOTO and p.file),
        )
        for r in _baby_records(records, baby_id)
    }


def _details(record: Record, what: str) -> dict[str, Any]:
    time = record.time
    details: dict[str, Any] = {
        "object_type": record.object_type,
        "object_id": record.object_id,
        "time": time.isoformat() if time is not None else None,
        "note": record.note or None,
    }
    if what == FEEDING:
        details["type"] = feeding_type(record)
        details["summary"] = summary(record)
    elif what == DIAPER and isinstance(record, Diaper):
        details["status"] = _DIAPER_STATUS.get(numeric_code(record.status) or -1)
    elif what == SLEEP and isinstance(record, Sleep):
        details["is_sleeping"] = record.is_running
        details["duration"] = _minutes(record.duration)
    elif what == MEDICINE:
        name, amount, unit = _medicine(record)
        details.update(medicine_name=name, amount=amount, unit=unit)
    return details


def activity_changes(
    before: Snapshot, records: Iterable[Record], baby_id: str, now: datetime
) -> tuple[dict[str, Seen], list[tuple[str, dict[str, Any]]]]:
    """Return a refresh's snapshot and the activity events it brings, oldest first.

    A new feed, diaper, sleep, bath or medicine fires its event when it happened within
    ``ANNOUNCE_WITHIN``. A sleep that stops running fires ``sleep_end``. A photo added to any
    record fires ``photo``. A record that is gone fires ``undo``.
    """
    mine = sorted(_baby_records(records, baby_id), key=lambda r: (r.time, r.object_id))
    after = snapshot(mine, baby_id)
    fired: list[tuple[str, dict[str, Any]]] = []
    for record in mine:
        seen = before.get(record.object_id)
        now_seen = after[record.object_id]
        what = now_seen.kind
        recent = record.time is not None and now - ANNOUNCE_WITHIN <= record.time <= now
        if seen is None:
            if what is not None and what != DOCTOR and recent:
                event = (SLEEP_START if now_seen.running else SLEEP_END) if what == SLEEP else what
                fired.append((event, _details(record, what)))
        elif what == SLEEP and seen.running and not now_seen.running:
            fired.append((SLEEP_END, _details(record, SLEEP)))
        if seen is None and not recent:
            continue
        new_pictures = now_seen.pictures - (seen.pictures if seen is not None else frozenset())
        for picture in sorted(new_pictures):
            fired.append(
                (PHOTO, {**_details(record, what or ""), "kind": what, "picture_id": picture})
            )
    for object_id, seen in before.items():
        if object_id not in after:
            fired.append(
                (UNDO, {"object_type": seen.object_type, "object_id": object_id, "kind": seen.kind})
            )
    return after, fired
