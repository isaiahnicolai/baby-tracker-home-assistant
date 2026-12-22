"""Fork: which activities each baby is still logged for, so alerts about the rest stay quiet.

As in Baby Tracker 1.x: a group is tracked when its newest record is from the last two weeks, a
baby younger than that tracks everything, and the options can set a baby's groups by hand.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

from pybabytracker import Record

from .coordinator import BabyData
from .extras import BabyExtras, age_days
from .fork_options import TRACKING_GROUPS, manual_tracking

TRACKING_WINDOW = timedelta(days=14)


def _recent(records: tuple[Record | None, ...], now: datetime) -> bool:
    return any(
        record is not None and record.time is not None and now - record.time <= TRACKING_WINDOW
        for record in records
    )


def detect_tracking(baby: BabyData, extras: BabyExtras | None, now: datetime) -> frozenset[str]:
    """Return the groups a baby's own records show are being logged."""
    days = age_days(extras.baby if extras is not None else None, now.date())
    if days is not None and days < TRACKING_WINDOW.days:
        return frozenset(TRACKING_GROUPS)
    newest: dict[str, tuple[Record | None, ...]] = {
        "feeds": (baby.feed, baby.last_nursing),
        "diapers": (baby.diaper,),
        "sleep": (baby.sleep,),
        "medicine": (baby.medicine,),
        "growth": (baby.weight, baby.length, baby.head),
        "temperature": (baby.temperature,),
    }
    tracked = {group for group, records in newest.items() if _recent(records, now)}
    if baby.running_sleep is not None:
        tracked.add("sleep")
    # A pump belongs to the account, so no baby's records say whether pumping is logged.
    tracked.add("pumping")
    return frozenset(tracked)


def tracked_groups(
    options: Mapping[str, Any], baby: BabyData, extras: BabyExtras | None, now: datetime
) -> tuple[frozenset[str], str]:
    """Return a baby's tracked groups and how they were chosen ("manual" or "auto")."""
    manual = manual_tracking(options, baby.baby_id)
    if manual is not None:
        return manual, "manual"
    return detect_tracking(baby, extras, now), "auto"
