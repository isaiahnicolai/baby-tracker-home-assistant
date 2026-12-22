"""Insights derived from a baby's logged data: age, feed and sleep timing, intake, diapers, growth.

Ported from Baby Tracker 1.x (its ``client/insights.py``). Everything here is a pure function over
plain data: no Home Assistant and no pybabytracker. Datetimes are timezone-aware, and "local"
hours are taken from the timezone of the ``now`` passed in.

These are rules of thumb from AAP and WHO guidance. They are meant to prompt a look at the data,
not to diagnose anything.
"""

from __future__ import annotations

import csv
import math
import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo
from itertools import pairwise
from pathlib import Path
from typing import NamedTuple

ML_PER_OZ = 29.5735295625
KG_PER_LB = 0.45359237
CM_PER_INCH = 2.54
DAYS_PER_MONTH = 30.4375  # 365.25 / 12, the WHO definition of a month


def parse_api_date(value: str | datetime | None) -> datetime | None:
    """Return a datetime from an app date ("yyyy-MM-dd HH:mm:ss +0000" or ISO), or None.

    A naive datetime is taken as UTC. An empty or unrecognised value gives None.
    """
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    text = str(value).strip().replace(" UTC", " +0000").replace(" GMT", " +0000")
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M:%S %z")
    except ValueError:
        pass
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


# --- 1. Age --------------------------------------------------------------------------------------

FULL_TERM_DAYS = 280  # 40 weeks
PREMATURE_BELOW_GESTATION_DAYS = 259  # born before 37 weeks is premature
MIN_PLAUSIBLE_GESTATION_DAYS = 154  # 22 weeks; a due date implying less is bad data
CORRECTION_ENDS_MONTHS = 24  # AAP: correct for prematurity until 24 months corrected
LATE_BIRTH_LIMIT_DAYS = 42  # born up to 6 weeks after the due date still has a gestation


@dataclass(frozen=True, slots=True)
class AgeInfo:
    """A baby's chronological and corrected age."""

    chronological_days: int
    corrected_days: int  # may be negative for a preemie still before their due date
    chronological_months: float
    corrected_months: float
    gestation_days: int | None  # None without a (plausible) due date
    premature: bool
    correction_days: int  # days subtracted; 0 when no correction applies
    correction_applied: bool


def age_info(
    dob: str | datetime | None, due_date: str | datetime | None, on: datetime
) -> AgeInfo | None:
    """Return the chronological and corrected age on a date, or None without a date of birth.

    Babies born before 37 weeks (259 days) get a corrected age of
    ``chronological - (280 - gestation_days)`` until they reach 24 months corrected, after which
    corrected equals chronological (AAP). A due date on or before the birth, or implying a
    gestation under 22 weeks (bad data), is not treated as prematurity.
    """
    born = parse_api_date(dob)
    if born is None:
        return None
    if on.tzinfo is None:
        on = on.replace(tzinfo=UTC)
    chronological = max(0, math.floor((on - born).total_seconds() / 86400))

    due = parse_api_date(due_date)
    gestation: int | None = None
    correction = 0
    premature = False
    if due is not None:
        early_days = round((due - born).total_seconds() / 86400)
        implied = FULL_TERM_DAYS - early_days
        if early_days > 0 and implied >= MIN_PLAUSIBLE_GESTATION_DAYS:
            gestation = implied
            if implied < PREMATURE_BELOW_GESTATION_DAYS:
                premature = True
                correction = early_days
        elif early_days <= 0 and -early_days <= LATE_BIRTH_LIMIT_DAYS:
            gestation = FULL_TERM_DAYS - early_days  # born at or after the due date

    corrected = chronological - correction
    if correction and corrected >= CORRECTION_ENDS_MONTHS * DAYS_PER_MONTH:
        correction = 0
        corrected = chronological
    return AgeInfo(
        chronological_days=chronological,
        corrected_days=corrected,
        chronological_months=chronological / DAYS_PER_MONTH,
        corrected_months=corrected / DAYS_PER_MONTH,
        gestation_days=gestation,
        premature=premature,
        correction_days=correction,
        correction_applied=correction > 0,
    )


# --- 2. Next feed --------------------------------------------------------------------------------


class Feed(NamedTuple):
    """One feed. ``end`` is None when unknown; ``amount_ml`` is None for nursing.

    ``kind`` is "Nursing", "Formula", "Pumped" or "OtherFeed".
    """

    start: datetime
    end: datetime | None
    amount_ml: float | None
    kind: str


DAY_START_HOUR = 7
DAY_END_HOUR = 19
MIN_INTERVAL_HOURS = 1.5
MAX_INTERVAL_HOURS = 6.0
MAX_USABLE_INTERVAL_HOURS = 12.0  # a longer gap is a logging gap, not an interval
SESSION_MERGE_MINUTES = 30  # feeds this close are one feed (top-ups, second side)
INTERVALS_PER_BUCKET = 8
MIN_INTERVALS = 3


@dataclass(frozen=True, slots=True)
class FeedPrediction:
    """When the next feed is likely, and what that rests on."""

    predicted_at: datetime | None  # None when there are no feeds to count from
    interval_hours: float
    basis: str  # "history" or "age_default"
    sample_count: int  # intervals the estimate came from
    bucket: str  # "day" (07:00-19:00) or "night"
    last_feed_at: datetime | None
    overdue: bool
    max_gap_hours: float | None  # wake-to-feed guidance, see feed_gap_guidance
    wake_by: datetime | None  # last feed + max_gap_hours


def default_interval_hours(age_days: float | None, *, night: bool = False) -> float:
    """Return the typical start-to-start feeding interval for an age; nights run 1 hour longer.

    Without a date of birth (None) it is the 1-2 month figure, not the newborn one.
    """
    months = 1.5 if age_days is None else age_days / DAYS_PER_MONTH
    if months < 1:
        hours = 2.5
    elif months < 2:  # noqa: PLR2004
        hours = 3.0
    elif months < 6:  # noqa: PLR2004
        hours = 3.5
    else:
        hours = 4.0
    return hours + (1.0 if night else 0.0)


def feed_gap_guidance(
    age_days: float | None, weight_kg: float | None = None, birth_weight_kg: float | None = None
) -> float | None:
    """Return the longest sensible stretch between feeds in hours, or None without a limit.

    AAP: wake a newborn to feed if they sleep more than 4-5 hours, until they have regained their
    birth weight; most formula-fed babies drop the night feed at 2-4 months or about 12 lb
    (5.4 kg). 4.5 h while under 14 days old or below birth weight; 5 h while under 2 months and
    under 5.4 kg (an unknown weight counts as under). None without an age: that is no basis for
    waking anyone.
    """
    if age_days is None:
        return None
    if age_days < 14:  # noqa: PLR2004
        return 4.5
    if weight_kg is not None and birth_weight_kg is not None and weight_kg < birth_weight_kg:
        return 4.5
    if age_days / DAYS_PER_MONTH < 2 and (weight_kg is None or weight_kg < 5.4):  # noqa: PLR2004
        return 5.0
    return None


def _is_day(moment: datetime, tz: tzinfo) -> bool:
    return DAY_START_HOUR <= moment.astimezone(tz).hour < DAY_END_HOUR


def _feed_session_starts(feeds: Sequence[Feed], now: datetime) -> list[datetime]:
    """Return the start times of feeds, with ones a few minutes after another merged into it."""
    starts: list[datetime] = []
    for feed in sorted(feeds, key=lambda f: f.start):
        if feed.start > now:
            continue
        if starts and feed.start - starts[-1] < timedelta(minutes=SESSION_MERGE_MINUTES):
            continue
        starts.append(feed.start)
    return starts


def predict_next_feed(
    feeds: Sequence[Feed],
    now: datetime,
    age_days: float | None,
    *,
    weight_kg: float | None = None,
    birth_weight_kg: float | None = None,
) -> FeedPrediction:
    """Return when the next feed is likely, from the pattern of recent feeds.

    Feeds less than 30 minutes after another count as part of it. The estimate is the median of
    the last up to 8 start-to-start intervals ending in the same part of the day as the next feed
    (day is 07:00-19:00 in ``now``'s timezone), falling back to all recent intervals when that
    part of the day has fewer than 3, and to age defaults when there are fewer than 3 at all.
    Clamped to 1.5-6 hours.
    """
    tz = now.tzinfo or UTC
    starts = _feed_session_starts(feeds, now)
    last = starts[-1] if starts else None

    day: list[float] = []
    night: list[float] = []
    pooled: list[float] = []
    for earlier, later in pairwise(starts):
        hours = (later - earlier).total_seconds() / 3600
        if hours > MAX_USABLE_INTERVAL_HOURS:
            continue
        pooled.append(hours)
        (day if _is_day(later, tz) else night).append(hours)
    pooled = pooled[-INTERVALS_PER_BUCKET:]

    def estimate(is_day: bool) -> tuple[float, str, int]:
        own = (day if is_day else night)[-INTERVALS_PER_BUCKET:]
        if len(own) >= MIN_INTERVALS:
            return statistics.median(own), "history", len(own)
        if len(pooled) >= MIN_INTERVALS:
            return statistics.median(pooled), "history", len(pooled)
        return default_interval_hours(age_days, night=not is_day), "age_default", len(pooled)

    def clamp(hours: float) -> float:
        return min(MAX_INTERVAL_HOURS, max(MIN_INTERVAL_HOURS, hours))

    # The interval depends on where the next feed lands, which depends on the interval: try the
    # daytime one, and if that lands at night use the night one.
    interval, basis, count = estimate(True)
    interval = clamp(interval)
    next_is_day = True
    if last is not None and not _is_day(last + timedelta(hours=interval), tz):
        interval, basis, count = estimate(False)
        interval = clamp(interval)
        next_is_day = False

    max_gap = feed_gap_guidance(age_days, weight_kg, birth_weight_kg)
    bucket = "day" if next_is_day else "night"
    if last is None:
        return FeedPrediction(None, interval, basis, count, bucket, None, False, max_gap, None)
    predicted = last + timedelta(hours=interval)
    return FeedPrediction(
        predicted_at=predicted,
        interval_hours=interval,
        basis=basis,
        sample_count=count,
        bucket=bucket,
        last_feed_at=last,
        overdue=predicted < now,
        max_gap_hours=max_gap,
        wake_by=last + timedelta(hours=max_gap) if max_gap else None,
    )


# --- 2b. Next sleep ------------------------------------------------------------------------------


class Sleep(NamedTuple):
    """One sleep. ``end`` is None while the baby is still asleep."""

    start: datetime
    end: datetime | None


# Typical awake time between sleeps ("wake windows") by corrected age, in hours: the ranges
# commonly published in pediatric sleep guidance for parents (a middle ground between sources).
# Each row is (age below which it applies, in months; window minimum; window maximum). The first
# row is 0-4 weeks.
WAKE_WINDOWS_HOURS: tuple[tuple[float, float, float], ...] = (
    (28 / DAYS_PER_MONTH, 35 / 60, 60 / 60),  # 0-4 weeks: 35-60 min
    (3, 60 / 60, 90 / 60),  # 1-2 months: 60-90 min
    (5, 75 / 60, 120 / 60),  # 3-4 months: 75-120 min
    (7, 2.0, 3.0),  # 5-6 months: 2-3 h
    (10, 2.5, 3.5),  # 7-9 months: 2.5-3.5 h
    (13, 3.0, 4.0),  # 10-12 months: 3-4 h
    (19, 4.0, 6.0),  # 13-18 months: 4-6 h
    (25, 5.0, 6.0),  # 19-24 months: 5-6 h
    (math.inf, 5.0, 6.0),  # beyond: 5-6 h
)
UNKNOWN_AGE_WINDOW_HOURS = (0.5, 6.0)  # without a date of birth the whole range is possible

# Typical length of a sleep to assume with too little history, by age: (age below which it
# applies, in months; nap minutes; night-time stretch hours).
DEFAULT_SLEEP_LENGTHS: tuple[tuple[float, float, float], ...] = (
    (3, 60, 4.0),
    (6, 75, 6.0),
    (12, 90, 10.0),
    (math.inf, 105, 10.0),
)

MAX_USABLE_WAKE_WINDOW_HOURS = 8.0  # a longer gap is a logging gap (or a night)
SLEEPS_PER_BUCKET = 6
MIN_SLEEP_SAMPLES = 3


@dataclass(frozen=True, slots=True)
class SleepPrediction:
    """When the baby will probably need sleep next, or wake from the sleep in progress."""

    is_asleep: bool
    asleep_since: datetime | None  # when the sleep in progress started
    expected_wake_at: datetime | None  # asleep_since + the usual length of such a sleep
    awake_since: datetime | None  # end of the last sleep, when awake
    wake_window_hours: float | None  # how long this baby usually stays awake (None asleep)
    window_min_hours: float  # the typical range for the age
    window_max_hours: float
    next_sleep_at: datetime | None  # awake_since + wake_window_hours; None while asleep
    overdue: bool  # awake and past next_sleep_at (asleep: past expected_wake_at)
    max_awake_hours: float  # the top of the age range: longest awake stretch before overtired
    basis: str  # "history" or "age_default"
    sample_count: int  # wake windows (awake) or sleeps (asleep) the estimate came from
    bucket: str  # "day" (07:00-19:00) or "night", of now (awake) or the sleep (asleep)


def wake_window_range(age_days: float | None) -> tuple[float, float]:
    """Return the (minimum, maximum) typical wake window in hours for a corrected age."""
    if age_days is None:
        return UNKNOWN_AGE_WINDOW_HOURS
    months = age_days / DAYS_PER_MONTH
    for below, low, high in WAKE_WINDOWS_HOURS:
        if months < below:
            return low, high
    return WAKE_WINDOWS_HOURS[-1][1], WAKE_WINDOWS_HOURS[-1][2]


def default_sleep_length_hours(age_days: float | None, *, night: bool = False) -> float:
    """Return a typical nap length (or night stretch) in hours; the 6-12 month one without age."""
    months = 9.0 if age_days is None else age_days / DAYS_PER_MONTH
    for below, nap_minutes, night_hours in DEFAULT_SLEEP_LENGTHS:
        if months < below:
            return night_hours if night else nap_minutes / 60
    return DEFAULT_SLEEP_LENGTHS[-1][2] if night else DEFAULT_SLEEP_LENGTHS[-1][1] / 60


def predict_next_sleep(
    sleeps: Sequence[Sleep], now: datetime, age_days: float | None
) -> SleepPrediction:
    """Return when the baby likely needs sleep next, or when a sleep in progress will end.

    ``age_days`` is the corrected age. A sleep that started before ``now`` and has no end, or
    ends after ``now``, is in progress; sleeps starting after ``now`` are ignored.

    Asleep: ``expected_wake_at`` is the start plus the median length of the last 6 completed
    sleeps of the same part of the day, or a typical length for the age with fewer than 3.

    Awake: the wake window is the median of the last 6 daytime ones (ignoring gaps over 8 hours),
    or the middle of the age's range with fewer than 3, clamped to that range. At night the baby
    is expected to go back to sleep as soon as they can, so ``next_sleep_at`` is never in the
    past and ``overdue`` stays False.
    """
    tz = now.tzinfo or UTC
    low, high = wake_window_range(age_days)
    ordered = sorted((s for s in sleeps if s.start <= now), key=lambda s: s.start)
    completed = [s for s in ordered if s.end is not None and s.start < s.end <= now]
    current = next((s for s in reversed(ordered) if s.end is None or s.end > now), None)

    if current is not None:
        night = not _is_day(current.start, tz)
        lengths = [
            (s.end - s.start).total_seconds() / 3600
            for s in completed
            if s.end is not None and _is_day(s.start, tz) != night
        ][-SLEEPS_PER_BUCKET:]
        if current.end is not None:
            expected, basis, count = current.end, "history", 0  # the end is already logged
        elif len(lengths) >= MIN_SLEEP_SAMPLES:
            expected = current.start + timedelta(hours=statistics.median(lengths))
            basis, count = "history", len(lengths)
        else:
            hours = default_sleep_length_hours(age_days, night=night)
            expected = current.start + timedelta(hours=hours)
            basis, count = "age_default", len(lengths)
        return SleepPrediction(
            is_asleep=True,
            asleep_since=current.start,
            expected_wake_at=expected,
            awake_since=None,
            wake_window_hours=None,
            window_min_hours=low,
            window_max_hours=high,
            next_sleep_at=None,
            overdue=expected < now,
            max_awake_hours=high,
            basis=basis,
            sample_count=count,
            bucket="night" if night else "day",
        )

    windows = [
        (later.start - earlier.end).total_seconds() / 3600
        for earlier, later in pairwise(completed)
        if earlier.end is not None and _is_day(later.start, tz)
    ]
    windows = [w for w in windows if 0 < w <= MAX_USABLE_WAKE_WINDOW_HOURS][-SLEEPS_PER_BUCKET:]
    if len(windows) >= MIN_SLEEP_SAMPLES:
        window, basis = statistics.median(windows), "history"
    else:
        window, basis = (low + high) / 2, "age_default"
    window = min(high, max(low, window))

    awake_since = completed[-1].end if completed else None
    next_sleep = awake_since + timedelta(hours=window) if awake_since else None
    night = not _is_day(now, tz)
    if next_sleep is not None and night:
        next_sleep = max(now, next_sleep)
    return SleepPrediction(
        is_asleep=False,
        asleep_since=None,
        expected_wake_at=None,
        awake_since=awake_since,
        wake_window_hours=window,
        window_min_hours=low,
        window_max_hours=high,
        next_sleep_at=next_sleep,
        overdue=next_sleep is not None and not night and next_sleep < now,
        max_awake_hours=high,
        basis=basis,
        sample_count=len(windows),
        bucket="night" if night else "day",
    )


# --- 2c. Bedtime ---------------------------------------------------------------------------------

BEDTIME_FROM_HOUR = 18  # a sleep starting at or after 6 PM local time is the night's sleep


@dataclass(frozen=True, slots=True)
class NightSleep:
    """One night's sleep, for graphing bedtimes."""

    date: str
    bedtime: str
    bedtime_minutes: int
    wake_time: str
    wake_time_minutes: int
    duration_hours: float


@dataclass(frozen=True, slots=True)
class BedtimeAnalysis:
    """Average bedtime and wake time over the night sleeps of the last days."""

    avg_bedtime: str | None = None
    avg_bedtime_minutes: int | None = None
    avg_wake_time: str | None = None
    avg_wake_time_minutes: int | None = None
    avg_sleep_duration_hours: float | None = None
    days_analyzed: int = 0
    per_day: tuple[NightSleep, ...] = ()


def clock_text(hours: float) -> str:
    """Return hours after midnight as a 12-hour clock time, such as "7:05 PM"."""
    hour = int(hours) % 24
    minute = round((hours - int(hours)) * 60)
    if minute == 60:  # noqa: PLR2004
        hour, minute = (hour + 1) % 24, 0
    period = "AM" if hour < 12 else "PM"  # noqa: PLR2004
    return f"{hour % 12 or 12}:{minute:02d} {period}"


def bedtime_analysis(sleeps: Sequence[Sleep], tz: tzinfo) -> BedtimeAnalysis:
    """Average the completed sleeps that started at or after 6 PM local time, as 1.x did."""
    nights: list[tuple[datetime, datetime]] = []
    for sleep in sorted(sleeps, key=lambda s: s.start):
        if sleep.end is None or sleep.end <= sleep.start:
            continue
        start = sleep.start.astimezone(tz)
        if start.hour >= BEDTIME_FROM_HOUR:
            nights.append((start, sleep.end.astimezone(tz)))
    if not nights:
        return BedtimeAnalysis()

    def hour_of(moment: datetime) -> float:
        return moment.hour + moment.minute / 60

    per_day = tuple(
        NightSleep(
            date=start.date().isoformat(),
            bedtime=clock_text(hour_of(start)),
            bedtime_minutes=round(hour_of(start) * 60),
            wake_time=clock_text(hour_of(end)),
            wake_time_minutes=round(hour_of(end) * 60),
            duration_hours=round((end - start).total_seconds() / 3600, 2),
        )
        for start, end in nights
    )
    bed = sum(hour_of(start) for start, _ in nights) / len(nights)
    wake = sum(hour_of(end) for _, end in nights) / len(nights)
    duration = sum(night.duration_hours for night in per_day) / len(nights)
    return BedtimeAnalysis(
        avg_bedtime=clock_text(bed),
        avg_bedtime_minutes=round(bed * 60),
        avg_wake_time=clock_text(wake),
        avg_wake_time_minutes=round(wake * 60),
        avg_sleep_duration_hours=round(duration, 1),
        days_analyzed=len(nights),
        per_day=per_day,
    )


# --- 3. Intake -----------------------------------------------------------------------------------

INTAKE_ML_PER_KG_MIN = 150
INTAKE_ML_PER_KG_MAX = 200
INTAKE_CAP_ML = 960  # 32 oz
INTAKE_MIN_AGE_DAYS = 7  # the first week's intake builds up from tiny volumes
INTAKE_MAX_AGE_DAYS = 183  # about 6 months: solids make milk intake meaningless
COUNTED_KINDS = ("Formula", "Pumped")


@dataclass(frozen=True, slots=True)
class IntakeAssessment:
    """The last 24 hours of bottle milk against what the baby's weight calls for."""

    actual_ml: float
    expected_min_ml: int | None
    expected_max_ml: int | None
    status: str  # "low", "ok", "high" or "unknown"
    reason: str
    bottle_feeds: int
    nursing_feeds: int
    ml_per_kg: float | None


def intake_assessment(
    feeds_last_24h: Sequence[Feed], weight_kg: float | None, age_days: float | None
) -> IntakeAssessment:
    """Compare the last 24 hours of bottle milk with 150-200 ml per kg per day.

    The AAP's 2.5 oz per lb (about 165 ml/kg) sits inside that range, and the day's total is
    capped at 960 ml (32 oz). Only Formula and Pumped amounts are summed. The result is "unknown"
    with no weight, under a week or over about 6 months old, with no feeds logged, or when
    nursing makes up more than half of the feeds.
    """
    bottles = [f for f in feeds_last_24h if f.kind in COUNTED_KINDS and f.amount_ml]
    nursing = [f for f in feeds_last_24h if f.kind == "Nursing"]
    # Rounded so float summation noise can't push a total that is exactly on a bound over it.
    actual = round(float(sum(f.amount_ml or 0.0 for f in bottles)), 1)
    total_feeds = len(feeds_last_24h)

    def unknown(reason: str, low: int | None = None, high: int | None = None) -> IntakeAssessment:
        per_kg = actual / weight_kg if weight_kg else None
        return IntakeAssessment(
            actual, low, high, "unknown", reason, len(bottles), len(nursing), per_kg
        )

    if not weight_kg or weight_kg <= 0:
        return unknown("No weight recorded")
    low = round(min(INTAKE_CAP_ML, weight_kg * INTAKE_ML_PER_KG_MIN))
    high = round(min(INTAKE_CAP_ML, weight_kg * INTAKE_ML_PER_KG_MAX))
    if age_days is None:
        return unknown("No date of birth, so the age is unknown", low, high)
    if age_days < INTAKE_MIN_AGE_DAYS:
        return unknown("Intake builds up over the first week", low, high)
    if age_days >= INTAKE_MAX_AGE_DAYS:
        return unknown("Over about 6 months, solids make milk volume a poor guide", low, high)
    if total_feeds == 0:
        return unknown("No feeds logged in the last 24 hours", low, high)
    if len(nursing) * 2 > total_feeds:
        return unknown("Mostly nursing, which isn't measured in ml", low, high)

    if actual < low:
        status, reason = "low", f"{actual:.0f} ml is under {low} ml ({INTAKE_ML_PER_KG_MIN} ml/kg)"
    elif actual > high:
        status = "high"
        reason = f"{actual:.0f} ml is over {high} ml ({INTAKE_ML_PER_KG_MAX} ml/kg)"
    else:
        status, reason = "ok", f"{actual:.0f} ml is within {low}-{high} ml for {weight_kg:g} kg"
    return IntakeAssessment(
        actual, low, high, status, reason, len(bottles), len(nursing), actual / weight_kg
    )


# --- 4. Diapers ----------------------------------------------------------------------------------

FULL_WET_FROM_DAY = 5
STOOLS_SETTLE_DAYS = 42


@dataclass(frozen=True, slots=True)
class DiaperAdequacy:
    """Whether the last 24 hours of diapers is enough for the baby's age."""

    status: str  # "ok", "low" or "unknown"
    wet_status: str
    stool_status: str
    wet_count: int | None
    dirty_count: int | None
    day_of_life: int  # the day of birth is day 1
    expected_min_wet: int
    low_below_wet: int  # fewer wet diapers than this is flagged
    expected_min_dirty: int  # 0 once infrequent stools are normal
    note: str


def diaper_adequacy(
    wet_count: int | None, dirty_count: int | None, age_days: float | None
) -> DiaperAdequacy:
    """Return whether the wet and dirty diaper counts are enough for the baby's age.

    Wet diapers, by day of life: day 1 at least 1, day 2 at least 2, day 3 at least 3, day 4 at
    least 4; from day 5 six or more are expected and fewer than 5 is flagged. Dirty diapers: in
    the first month at least 3 a day are expected (fewer in the first 3 days); after 6 weeks
    infrequent stools are normal; in between there is no flag.
    """
    if age_days is None:
        return DiaperAdequacy(
            "unknown",
            "unknown",
            "unknown",
            wet_count,
            dirty_count,
            0,
            0,
            0,
            0,
            "No date of birth, so the age is unknown",
        )
    day = int(age_days) + 1
    if day < FULL_WET_FROM_DAY:
        expected_wet = low_below = day
    else:
        expected_wet, low_below = 6, 5
    if age_days < DAYS_PER_MONTH:
        expected_dirty = min(day, 3)
        note = "At least 3 stools a day are expected in the first month"
    elif age_days < STOOLS_SETTLE_DAYS:
        expected_dirty = 0
        note = "Stools are settling into their own pattern"
    else:
        expected_dirty = 0
        note = "Infrequent stools are normal after 6 weeks"

    wet_status = "unknown" if wet_count is None else ("low" if wet_count < low_below else "ok")
    stool_status = (
        "unknown" if dirty_count is None else ("low" if dirty_count < expected_dirty else "ok")
    )
    if "low" in (wet_status, stool_status):
        status = "low"
    elif "unknown" in (wet_status, stool_status):
        status = "unknown" if wet_status == "unknown" else wet_status
    else:
        status = "ok"
    return DiaperAdequacy(
        status,
        wet_status,
        stool_status,
        wet_count,
        dirty_count,
        day,
        expected_wet,
        low_below,
        expected_dirty,
        note,
    )


# --- 5. Growth percentiles (WHO Child Growth Standards, 0-24 months) -----------------------------

DATA_DIR = Path(__file__).parent / "data"
MAX_GROWTH_MONTHS = 24
MAX_Z = 5.0
GROWTH_KINDS = ("weight", "length", "head")
_NORMAL = statistics.NormalDist()
_Z3 = _NORMAL.inv_cdf(0.03)
_Z97 = _NORMAL.inv_cdf(0.97)

type LmsRow = tuple[float, float, float, float]


def _read_table(sex: str, kind: str) -> tuple[LmsRow, ...]:
    """Return the (month, L, M, S) rows of a WHO table, ascending by month."""
    path = DATA_DIR / f"who-{'boys' if sex == 'male' else 'girls'}-{kind}.csv"
    with path.open(newline="", encoding="utf-8-sig") as handle:
        rows = [
            (float(r["Month"]), float(r["L"]), float(r["M"]), float(r["S"]))
            for r in csv.DictReader(handle)
        ]
    return tuple(sorted(rows))


# Read when the module is imported (Home Assistant imports integrations off the event loop), so
# working out a percentile never touches the disk.
_TABLES: dict[tuple[str, str], tuple[LmsRow, ...]] = {
    (sex, kind): _read_table(sex, kind) for sex in ("male", "female") for kind in GROWTH_KINDS
}


@dataclass(frozen=True, slots=True)
class GrowthPercentile:
    """Where a measurement sits on the WHO growth standard for age and sex."""

    kind: str
    age_months: float
    value: float
    z: float  # clamped to +-5
    percentile: float  # 0-100
    p3: float
    p50: float
    p97: float


def normalize_sex(sex: str | bool | None) -> str | None:
    """Return "male" or "female" from the app's gender (or a name), or None when unknown.

    The app syncs the baby's gender as text: "true"/"1" is a boy and "false"/"0" a girl.
    """
    if isinstance(sex, bool):
        return "male" if sex else "female"
    text = (sex or "").strip().lower()
    if text in ("male", "m", "boy", "b", "true", "1"):
        return "male"
    if text in ("female", "f", "girl", "g", "false", "0"):
        return "female"
    return None


def _lms_at(sex: str, kind: str, months: float) -> tuple[float, float, float]:
    """Return L, M and S at an age, linearly interpolated between the tabulated months."""
    table = _TABLES[sex, kind]
    months = min(max(months, table[0][0]), table[-1][0])
    for (m0, l0, mid0, s0), (m1, l1, mid1, s1) in pairwise(table):
        if m0 <= months <= m1:
            frac = (months - m0) / (m1 - m0) if m1 > m0 else 0.0
            return (l0 + (l1 - l0) * frac, mid0 + (mid1 - mid0) * frac, s0 + (s1 - s0) * frac)
    return table[-1][1], table[-1][2], table[-1][3]


def _value_at_z(lam: float, m: float, s: float, z: float) -> float:
    if lam == 0:
        return m * math.exp(s * z)
    return float(m * (1 + lam * s * z) ** (1 / lam))


def growth_percentile(
    sex: str, age_months: float, measure: float, kind: str
) -> GrowthPercentile | None:
    """Return where a measurement sits on the WHO standard, or None past 24 months.

    ``sex`` is "male" or "female". ``measure`` is kg for "weight" and cm for "length" and
    "head". ``age_months`` should be the corrected age for a preemie. L, M and S are interpolated
    between the tabulated months; ``z = ((X/M)**L - 1) / (L*S)`` (``ln(X/M)/S`` when L is 0),
    clamped to +-5. Also returns the 3rd, 50th and 97th percentile values at that age. None for a
    non-positive measurement. Raises ValueError for an unknown ``kind`` or ``sex``.
    """
    if kind not in GROWTH_KINDS or sex not in ("male", "female"):
        raise ValueError(f"no WHO table for {sex!r} {kind!r}")
    if measure <= 0 or age_months > MAX_GROWTH_MONTHS:
        return None
    age = max(0.0, age_months)
    lam, m, s = _lms_at(sex, kind, age)
    z = math.log(measure / m) / s if lam == 0 else ((measure / m) ** lam - 1) / (lam * s)
    z = max(-MAX_Z, min(MAX_Z, z))
    return GrowthPercentile(
        kind=kind,
        age_months=age,
        value=measure,
        z=z,
        percentile=_NORMAL.cdf(z) * 100,
        p3=_value_at_z(lam, m, s, _Z3),
        p50=m,
        p97=_value_at_z(lam, m, s, _Z97),
    )


# --- 6. Weight velocity --------------------------------------------------------------------------

MIN_VELOCITY_SPAN_DAYS = 5
# Approximate normal gain in g/day. These round the WHO weight velocity medians (about 30 g/day
# at 1 month falling to about 10 g/day by a year) into bands.
VELOCITY_BANDS: tuple[tuple[float, float, float], ...] = (
    (4 * DAYS_PER_MONTH, 20.0, 35.0),  # 0-4 months
    (6 * DAYS_PER_MONTH, 12.0, 20.0),  # 4-6 months
    (12 * DAYS_PER_MONTH, 8.0, 12.0),  # 6-12 months
)
VELOCITY_MIN_AGE_DAYS = 14  # newborns lose weight first; compare with birth weight instead


@dataclass(frozen=True, slots=True)
class WeightVelocity:
    """Weight gain per day between two weights, against the expected band for the age."""

    status: str  # "low", "ok", "high" or "unknown"
    grams_per_day: float | None = None
    expected_min: float | None = None
    expected_max: float | None = None
    span_days: float | None = None
    from_at: datetime | None = None
    to_at: datetime | None = None
    reason: str = ""


def weight_velocity(
    measurements: Sequence[tuple[datetime, float]], age_days: float
) -> WeightVelocity:
    """Return the gain in g/day from the latest earlier weight at least 5 days before the latest.

    ``measurements`` are ``(datetime, kg)``. Expected bands: 0-4 months 20-35 g/day, 4-6 months
    12-20, 6-12 months 8-12. Unknown under 14 days old (the early dip and regain) or over a year.
    """
    points = sorted((p for p in measurements if p[1]), key=lambda p: p[0])
    if len(points) < 2:  # noqa: PLR2004
        return WeightVelocity("unknown", reason="Needs two weights")
    latest = points[-1]
    earlier = next(
        (
            p
            for p in reversed(points[:-1])
            if latest[0] - p[0] >= timedelta(days=MIN_VELOCITY_SPAN_DAYS)
        ),
        None,
    )
    if earlier is None:
        return WeightVelocity(
            "unknown", reason=f"Needs two weights at least {MIN_VELOCITY_SPAN_DAYS} days apart"
        )
    span = (latest[0] - earlier[0]).total_seconds() / 86400
    grams = (latest[1] - earlier[1]) * 1000 / span

    band = next(((low, high) for limit, low, high in VELOCITY_BANDS if age_days < limit), None)
    if age_days < VELOCITY_MIN_AGE_DAYS or band is None:
        return WeightVelocity(
            "unknown",
            grams_per_day=grams,
            span_days=span,
            from_at=earlier[0],
            to_at=latest[0],
            reason="No expected range for this age",
        )
    low, high = band
    status = "low" if grams < low else "high" if grams > high else "ok"
    return WeightVelocity(
        status,
        grams_per_day=grams,
        expected_min=low,
        expected_max=high,
        span_days=span,
        from_at=earlier[0],
        to_at=latest[0],
        reason=f"{grams:.0f} g/day against {low:.0f}-{high:.0f} g/day expected",
    )
