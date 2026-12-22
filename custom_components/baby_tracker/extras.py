"""What this fork adds to each refresh: the derived figures Baby Tracker 1.x showed.

Will's coordinator keeps each baby's newest records (``BabyData``). This module works out the rest
from the engine's records, once per refresh, into frozen dataclasses that compare by value, so an
unchanged refresh still writes nothing. Everything here is a plain function of the records and
the time it is given, which keeps it testable without Home Assistant.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING

from pybabytracker import (
    DIAPER_DIRTY,
    DIAPER_MIXED,
    DIAPER_WET,
    UNIT_OUNCES,
    Baby,
    Bath,
    DayTotals,
    Diaper,
    DoctorVisit,
    Formula,
    Milestone,
    Nursing,
    OtherActivity,
    Pump,
    Pumped,
    Record,
    Sleep,
    Vaccine,
    Volume,
    day_totals,
    numeric_code,
)

from .predictions import BabyInsights

if TYPE_CHECKING:
    from .activity_log import AttachedPicture

ML_PER_OZ = 29.5735295625

# Days covered by the feeding, diaper and pump summaries.
SUMMARY_DAYS = 7

# The ages (in days, inclusive) and hours between feeds after which a feed counts as due.
FEEDING_THRESHOLDS: tuple[tuple[int, int, float], ...] = (
    (0, 30, 3.5),
    (31, 90, 4.5),
    (91, 180, 5.5),
    (181, 99999, 6.0),
)

# The activity name 1.x logged a bath under (it logged baths as activities).
BATH_ACTIVITY = "bath"

# How many records the recent entries sensor lists.
RECENT_COUNT = 10


def milliliters(volume: Volume | None) -> float:
    """Return a volume in milliliters, 0 without one."""
    if volume is None:
        return 0.0
    return volume.value * ML_PER_OZ if volume.unit == UNIT_OUNCES else volume.value


def _time_key(record: Record) -> tuple[float, float]:
    time = record.time.timestamp() if record.time is not None else 0.0
    stamp = record.timestamp.timestamp() if record.timestamp is not None else 0.0
    return (time, stamp)


def _newest(records: Iterable[Record]) -> Record | None:
    return max((r for r in records if r.time is not None), key=_time_key, default=None)


def _status(diaper: Diaper) -> int | None:
    return numeric_code(diaper.status)


def is_wet(diaper: Diaper) -> bool:
    """Return whether a diaper is wet, or mixed."""
    return _status(diaper) in (DIAPER_WET, DIAPER_MIXED)


def is_dirty(diaper: Diaper) -> bool:
    """Return whether a diaper is dirty, or mixed."""
    return _status(diaper) in (DIAPER_DIRTY, DIAPER_MIXED)


def is_bath(record: Record) -> bool:
    """Return whether a record is a bath, logged as one or as an activity called Bath."""
    if isinstance(record, Bath):
        return True
    if isinstance(record, OtherActivity):
        return (record.activity_name or "").strip().lower() == BATH_ACTIVITY
    return False


def age_days(baby: Baby | None, today: date) -> int | None:
    """Return how many days old a baby is, or None without a birth date."""
    born = parse_day(baby.dob if baby is not None else None)
    return (today - born).days if born is not None else None


def parse_day(value: str | None) -> date | None:
    """Read a date the app wrote (``2026-01-31`` or a longer ISO time), or None."""
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def feeding_threshold_hours(days: int | None) -> float:
    """Return the hours between feeds after which a feed is due, for a baby's age."""
    if days is None or days < 0:
        return FEEDING_THRESHOLDS[0][2]
    for low, high, hours in FEEDING_THRESHOLDS:
        if low <= days <= high:
            return hours
    return FEEDING_THRESHOLDS[-1][2]


@dataclass(frozen=True, slots=True)
class WeekSummary:
    """A baby's last ``SUMMARY_DAYS`` days, counted as 1.x counted them."""

    days: int = SUMMARY_DAYS
    totals: DayTotals = field(default_factory=DayTotals)
    nursing_count: int = 0
    formula_count: int = 0
    pumped_count: int = 0
    left_minutes: int = 0
    right_minutes: int = 0
    formula_ml: float = 0.0
    pumped_ml: float = 0.0
    pee_colors: tuple[tuple[int, int], ...] = ()
    poopy_streak: int = 0

    @property
    def bottle_count(self) -> int:
        """Return the bottles of formula or pumped milk."""
        return self.formula_count + self.pumped_count

    @property
    def bottle_ml(self) -> float:
        """Return the milliliters of formula and pumped milk."""
        return self.formula_ml + self.pumped_ml

    def per_day(self, count: float) -> float:
        """Return a count's daily average over the window, to one decimal."""
        return round(count / self.days, 1)


@dataclass(frozen=True, slots=True)
class PumpSummary:
    """Pump sessions over the last ``SUMMARY_DAYS`` days."""

    sessions: int = 0
    milliliters: float = 0.0
    minutes: int = 0


@dataclass(frozen=True, slots=True)
class BabyExtras:
    """What 1.x showed for one baby beyond what ``BabyData`` holds."""

    baby: Baby | None = None
    last_wet_diaper: Record | None = None
    last_dirty_diaper: Record | None = None
    last_bath: Record | None = None
    last_milestone: Record | None = None
    last_doctor_visit: Record | None = None
    last_vaccine: Record | None = None
    last_activity: Record | None = None
    week: WeekSummary = field(default_factory=WeekSummary)
    today_sleep_minutes: int = 0
    pump: PumpSummary = field(default_factory=PumpSummary)
    recent: tuple[Record, ...] = ()
    insights: BabyInsights | None = None
    # The newest record the calendar shows, and the newest photos on the baby's records.
    last_event: Record | None = None
    pictures: tuple[AttachedPicture, ...] = ()


@dataclass(frozen=True, slots=True)
class MedicineOption:
    """A medicine on the account's list, for the Medicine select."""

    name: str
    dose: float | None = None  # its usual dose, when it has one above zero
    unit: str | None = None


@dataclass(frozen=True, slots=True)
class AccountExtras:
    """Figures for the whole account."""

    pumped_ml: float = 0.0
    fed_ml: float = 0.0
    medicines: tuple[MedicineOption, ...] = ()

    @property
    def inventory_ml(self) -> float:
        """Return the pumped milk in store: everything pumped minus every pumped bottle fed."""
        return round(self.pumped_ml - self.fed_ml, 1)


def _int(value: object) -> int:
    number = numeric_code(value)
    return max(number, 0) if number is not None else 0


def _pump_ml(pump: Pump) -> float:
    """Return a pump's total, or its two sides without one, as the app counts inventory."""
    total = milliliters(pump.volume)
    if total:
        return total
    return milliliters(pump.left_volume) + milliliters(pump.right_volume)


def week_summary(
    records: list[Record], baby_id: str, start: datetime, end: datetime, today: date
) -> WeekSummary:
    """Count a baby's feeds and diapers from ``start`` to ``end``."""
    nursing = formula = pumped = left = right = 0
    formula_ml = pumped_ml = 0.0
    pee: Counter[int] = Counter()
    dirty_days: set[date] = set()
    for record in records:
        if record.time is None or record.baby_id != baby_id:
            continue
        if isinstance(record, Diaper) and is_dirty(record):
            # The local day, as the streak counts days back from today.
            dirty_days.add(record.time.astimezone(end.tzinfo).date())
        if not start <= record.time < end:
            continue
        if isinstance(record, Nursing):
            nursing += 1
            left += _int(record.left_duration)
            right += _int(record.right_duration)
        elif isinstance(record, Formula):
            formula += 1
            formula_ml += milliliters(record.volume)
        elif isinstance(record, Pumped):
            pumped += 1
            pumped_ml += milliliters(record.volume)
        elif isinstance(record, Diaper) and is_wet(record):
            color = numeric_code(record.pee_color)
            if color is not None:
                pee[color] += 1
    streak = 0
    while today - timedelta(days=streak) in dirty_days:
        streak += 1
    return WeekSummary(
        totals=day_totals(records, baby_id, start, end),
        nursing_count=nursing,
        formula_count=formula,
        pumped_count=pumped,
        left_minutes=left,
        right_minutes=right,
        formula_ml=formula_ml,
        pumped_ml=pumped_ml,
        pee_colors=tuple(sorted(pee.items())),
        poopy_streak=streak,
    )


def sleep_minutes(records: Iterable[Record], baby_id: str, start: datetime, end: datetime) -> int:
    """Return the minutes of finished sleeps that started from ``start`` up to ``end``."""
    return sum(
        _int(record.duration)
        for record in records
        if isinstance(record, Sleep)
        and record.baby_id == baby_id
        and record.time is not None
        and start <= record.time < end
        and not record.is_running
    )


def pump_summary(records: Iterable[Record], start: datetime, end: datetime) -> PumpSummary:
    """Sum the pump sessions from ``start`` up to ``end``, for the whole account."""
    sessions = minutes = 0
    total = 0.0
    for record in records:
        if isinstance(record, Pump) and record.time is not None and start <= record.time < end:
            sessions += 1
            total += _pump_ml(record)
            minutes += _int(record.left_duration) + _int(record.right_duration)
    return PumpSummary(sessions, round(total, 1), minutes)


def baby_extras(
    records: list[Record],
    babies: Mapping[str, Baby],
    baby_id: str,
    *,
    today_start: datetime,
    now: datetime,
    today: date,
    insights: BabyInsights | None = None,
    last_event: Record | None = None,
    pictures: tuple[AttachedPicture, ...] = (),
) -> BabyExtras:
    """Work out one baby's figures. ``today_start`` is local midnight."""
    mine = [r for r in records if r.baby_id == baby_id and r.time is not None]
    diapers = [r for r in mine if isinstance(r, Diaper)]
    week_start = today_start - timedelta(days=SUMMARY_DAYS - 1)
    return BabyExtras(
        baby=babies.get(baby_id),
        last_wet_diaper=_newest(d for d in diapers if is_wet(d)),
        last_dirty_diaper=_newest(d for d in diapers if is_dirty(d)),
        last_bath=_newest(r for r in mine if is_bath(r)),
        last_milestone=_newest(r for r in mine if isinstance(r, Milestone)),
        last_doctor_visit=_newest(r for r in mine if isinstance(r, DoctorVisit)),
        last_vaccine=_newest(r for r in mine if isinstance(r, Vaccine)),
        last_activity=_newest(r for r in mine if isinstance(r, OtherActivity) and not is_bath(r)),
        week=week_summary(mine, baby_id, week_start, now, today),
        today_sleep_minutes=sleep_minutes(mine, baby_id, today_start, now),
        pump=pump_summary(records, week_start, now),
        recent=tuple(
            sorted(
                (r for r in mine if r.time is not None and r.time <= now),
                key=_time_key,
                reverse=True,
            )[:RECENT_COUNT]
        ),
        insights=insights,
        last_event=last_event,
        pictures=pictures,
    )


def medicine_option(name: str, selection: Mapping[str, object]) -> MedicineOption:
    """Return a medicine from its pick-list entry, with its usual dose and unit."""
    dose = selection.get("amountPerTime")
    usual = (
        float(dose)
        if isinstance(dose, int | float) and not isinstance(dose, bool) and dose > 0
        else None
    )
    unit = selection.get("unit")
    return MedicineOption(name, usual, unit if isinstance(unit, str) and unit else None)


def account_extras(
    records: Iterable[Record], medicines: tuple[MedicineOption, ...] = ()
) -> AccountExtras:
    """Work out the account's figures."""
    pumped = fed = 0.0
    for record in records:
        if record.time is None:
            continue
        if isinstance(record, Pump):
            pumped += _pump_ml(record)
        elif isinstance(record, Pumped):
            fed += milliliters(record.volume)
    return AccountExtras(round(pumped, 1), round(fed, 1), medicines)
