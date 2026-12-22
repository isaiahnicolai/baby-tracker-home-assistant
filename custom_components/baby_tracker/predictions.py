"""Gather a baby's records into the inputs of insights.py, as Baby Tracker 1.x did from SQLite.

``baby_insights`` runs once per refresh for each baby. It reads the engine's records and returns
one frozen ``BabyInsights``, which compares by value, so an unchanged refresh writes nothing.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from pybabytracker import (
    BUILT_IN_FOODS,
    SIDE_LEFT,
    SIDE_RIGHT,
    UNIT_INCHES,
    UNIT_OUNCES,
    UNIT_POUNDS,
    Baby,
    Formula,
    Growth,
    LastBreast,
    Measurement,
    Milestone,
    Nursing,
    OtherFeed,
    Pumped,
    Record,
    SelectionChoice,
    Sleep,
    Vaccine,
    VolumeMeasure,
    day_totals,
    numeric_code,
)

from . import insights
from .insights import (
    CM_PER_INCH,
    KG_PER_LB,
    ML_PER_OZ,
    AgeInfo,
    BedtimeAnalysis,
    DiaperAdequacy,
    FeedPrediction,
    GrowthPercentile,
    IntakeAssessment,
    SleepPrediction,
    WeightVelocity,
)

# Days of feeds and sleeps the predictions look back over, and of nights the bedtime analysis
# averages.
INSIGHT_DAYS = 7
BEDTIME_DAYS = 14

# A first weight this soon after the birth counts as the birth weight.
BIRTH_WEIGHT_DAYS = 14

# A running sleep timer older than this never ended: it isn't a sleep in progress.
RUNNING_SLEEP_LIMIT = timedelta(hours=24)

# A sleep or nursing session longer than this is bad data, and gives the feed or sleep no end.
MAX_SESSION_MINUTES = 48 * 60

_BOTTLE_FOODS = frozenset(
    choice.object_id for choice in BUILT_IN_FOODS if choice.selection.get("bottle") == "true"
)
_OUNCE_UNITS = frozenset({"oz", "fl oz", "ounce", "ounces"})
_MILLILITER_UNITS = frozenset({"ml", "milliliter", "milliliters"})
_NEXT_SIDE = {SIDE_LEFT: "right", SIDE_RIGHT: "left"}
_SIDE_NAMES = {SIDE_LEFT: "left", SIDE_RIGHT: "right"}


@dataclass(frozen=True, slots=True)
class Upcoming:
    """A milestone or vaccine the baby hasn't logged yet."""

    name: str
    for_age_months: int


@dataclass(frozen=True, slots=True)
class MeasuredPercentile:
    """A growth percentile and when its measurement was taken."""

    percentile: GrowthPercentile
    measured_at: datetime


@dataclass(frozen=True, slots=True)
class NextBreast:
    """Which breast to offer next: the other side from the newest nursing or pump."""

    next_side: str = "unknown"  # "left", "right" or "unknown"
    last_side: str = "unknown"
    last_type: str | None = None  # "nursing" or "pump"
    last_time: datetime | None = None


@dataclass(frozen=True, slots=True)
class BabyInsights:
    """Everything insights.py works out for one baby."""

    age: AgeInfo | None
    next_feed: FeedPrediction
    next_sleep: SleepPrediction
    intake: IntakeAssessment
    diapers: DiaperAdequacy | None
    growth: Mapping[str, MeasuredPercentile] = field(default_factory=dict)
    weight_velocity: WeightVelocity | None = None
    bedtime: BedtimeAnalysis = field(default_factory=BedtimeAnalysis)
    next_breast: NextBreast = field(default_factory=NextBreast)
    upcoming_milestones: tuple[Upcoming, ...] = ()
    upcoming_vaccines: tuple[Upcoming, ...] = ()


def _milliliters(value: float | None, unit: str | None) -> float | None:
    if value is None:
        return None
    return value * ML_PER_OZ if unit == UNIT_OUNCES else value


def _other_feed_ml(feed: OtherFeed) -> float | None:
    """Return a drink's amount in milliliters, or None when its unit isn't a volume."""
    unit = (feed.unit or "").strip().casefold()
    quantity = feed.quantity
    if quantity is None:
        return None
    if unit in _OUNCE_UNITS:
        return quantity * ML_PER_OZ
    if unit in _MILLILITER_UNITS:
        return quantity
    if unit:
        return None
    if isinstance(feed.amount, VolumeMeasure):
        volume = feed.amount.volume
        return _milliliters(volume.value, volume.unit) if volume is not None else None
    scale = numeric_code(feed.is_english_scale)
    return quantity * ML_PER_OZ if scale == 1 else quantity if scale == 0 else None


def is_bottle_feed(feed: OtherFeed) -> bool:
    """Return whether an other feed is a drink offered by bottle (water, juice, milk...)."""
    food = feed.feed_type if isinstance(feed.feed_type, Mapping) else {}
    flag = food.get("bottle")
    if flag is not None:
        return flag in ("true", True)
    return food.get("objectID") in _BOTTLE_FOODS or feed.type_id in _BOTTLE_FOODS


def _feeds(records: Iterable[Record]) -> list[insights.Feed]:
    feeds: list[insights.Feed] = []
    for record in records:
        start = record.time
        if start is None:
            continue
        if isinstance(record, Nursing):
            sides = (record.left_duration, record.right_duration, record.both_duration)
            minutes = sum(max(numeric_code(side) or 0, 0) for side in sides)
            usable = 0 < minutes <= MAX_SESSION_MINUTES
            end = start + timedelta(minutes=minutes) if usable else None
            feeds.append(insights.Feed(start, end, None, "Nursing"))
        elif isinstance(record, Formula | Pumped):
            volume = record.volume
            amount = _milliliters(volume.value, volume.unit) if volume is not None else None
            feeds.append(insights.Feed(start, None, amount, record.object_type))
        elif isinstance(record, OtherFeed) and is_bottle_feed(record):
            feeds.append(insights.Feed(start, None, _other_feed_ml(record), "OtherFeed"))
    feeds.sort(key=lambda feed: feed.start)
    return feeds


def _sleeps(records: Iterable[Record], now: datetime) -> list[insights.Sleep]:
    sleeps: list[insights.Sleep] = []
    for record in records:
        if not isinstance(record, Sleep) or record.time is None:
            continue
        minutes = numeric_code(record.duration) or 0
        if minutes > MAX_SESSION_MINUTES:
            continue
        if minutes > 0:
            sleeps.append(insights.Sleep(record.time, record.time + timedelta(minutes=minutes)))
        elif record.is_running and timedelta(0) <= now - record.time < RUNNING_SLEEP_LIMIT:
            sleeps.append(insights.Sleep(record.time, None))
    sleeps.sort(key=lambda sleep: sleep.start)
    return sleeps


def _kilograms(reading: Measurement | None) -> float | None:
    if reading is None or not math.isfinite(reading.value) or reading.value <= 0:
        return None
    return reading.value * KG_PER_LB if reading.unit == UNIT_POUNDS else reading.value


def _centimeters(reading: Measurement | None) -> float | None:
    if reading is None or not math.isfinite(reading.value) or reading.value <= 0:
        return None
    return reading.value * CM_PER_INCH if reading.unit == UNIT_INCHES else reading.value


def _measurements(growth: Sequence[Growth]) -> dict[str, list[tuple[datetime, float]]]:
    """Return each kind's measurements (kg or cm) oldest first."""
    found: dict[str, list[tuple[datetime, float]]] = {kind: [] for kind in insights.GROWTH_KINDS}
    for record in growth:
        if record.time is None:
            continue
        for kind, value in (
            ("weight", _kilograms(record.weight_reading)),
            ("length", _centimeters(record.length_reading)),
            ("head", _centimeters(record.head_reading)),
        ):
            if value is not None:
                found[kind].append((record.time, value))
    for points in found.values():
        points.sort(key=lambda point: point[0])
    return found


def _upcoming(choices: Iterable[SelectionChoice], logged: set[str]) -> tuple[Upcoming, ...]:
    """Return the choices not logged yet, by the age (months) they are expected at, then name."""
    items = [
        Upcoming(choice.name, max(numeric_code(choice.selection.get("forAge")) or 0, 0))
        for choice in choices
        if choice.object_id not in logged
    ]
    return tuple(sorted(items, key=lambda item: (item.for_age_months, item.name.casefold())))


def _selection_id(selection: object) -> str | None:
    object_id = selection.get("objectID") if isinstance(selection, Mapping) else None
    return object_id if isinstance(object_id, str) and object_id else None


def next_breast(last: LastBreast | None) -> NextBreast:
    """Return the side to offer next: the other side from the newest nursing or pump."""
    if last is None:
        return NextBreast()
    return NextBreast(
        next_side=_NEXT_SIDE.get(last.side, "unknown"),
        last_side=_SIDE_NAMES.get(last.side, "unknown"),
        last_type=last.kind,
        last_time=last.time,
    )


def baby_insights(
    records: Sequence[Record],
    baby: Baby | None,
    *,
    now: datetime,
    last_breast: LastBreast | None = None,
    milestones: Iterable[SelectionChoice] = (),
    vaccines: Iterable[SelectionChoice] = (),
) -> BabyInsights:
    """Work out one baby's insights from that baby's records, as 1.x's get_insights did.

    ``records`` are the baby's own. ``milestones`` and ``vaccines`` are the pick lists the baby's
    records can name; ``last_breast`` is the account's newest nursing or pump.
    """
    age = insights.age_info(baby.dob, baby.due_day, now) if baby is not None else None
    # Corrected age drives feeding and growth expectations; the day of life for diapers is the
    # chronological one. None without a date of birth: the answers are then "unknown".
    corrected_days = max(0, age.corrected_days) if age else None

    growth = sorted(
        (r for r in records if isinstance(r, Growth) and r.time is not None),
        key=lambda r: r.time or now,
    )
    measured = _measurements(growth)
    weights = measured["weight"]
    weight_kg = weights[-1][1] if weights else None
    birth_weight_kg = None
    born = insights.parse_api_date(baby.dob) if baby is not None else None
    if weights and born is not None and weights[0][0] - born <= timedelta(days=BIRTH_WEIGHT_DAYS):
        birth_weight_kg = weights[0][1]

    since = now - timedelta(days=INSIGHT_DAYS)
    feeds = [f for f in _feeds(records) if f.start >= since]
    all_sleeps = _sleeps(records, now)
    sleeps = [s for s in all_sleeps if s.start >= since]
    day_ago = now - timedelta(hours=24)

    diapers = None
    if age is not None and baby is not None:
        totals = day_totals(records, baby.object_id, day_ago, now)
        diapers = insights.diaper_adequacy(
            totals.wet + totals.mixed, totals.dirty + totals.mixed, age.chronological_days
        )

    percentiles: dict[str, MeasuredPercentile] = {}
    velocity = None
    sex = insights.normalize_sex(baby.gender) if baby is not None else None
    if baby is not None and age is not None:
        for kind, points in measured.items():
            if not points or sex is None:
                continue
            when, value = points[-1]
            at = insights.age_info(baby.dob, baby.due_day, when)
            if at is None:
                continue
            result = insights.growth_percentile(sex, at.corrected_months, value, kind)
            if result is not None:
                percentiles[kind] = MeasuredPercentile(result, when)
        if weights:
            at = insights.age_info(baby.dob, baby.due_day, weights[-1][0])
            velocity = insights.weight_velocity(weights, max(0, at.corrected_days if at else 0))

    bedtime_since = now - timedelta(days=BEDTIME_DAYS)
    logged_milestones = {
        found
        for r in records
        if isinstance(r, Milestone)
        for found in (_selection_id(r.milestone_type), r.milestone_selection_id)
        if found
    }
    logged_vaccines = {
        found
        for r in records
        if isinstance(r, Vaccine)
        for found in (_selection_id(r.vaccine_type), r.vacc_id)
        if found
    }
    return BabyInsights(
        age=age,
        next_feed=insights.predict_next_feed(
            feeds, now, corrected_days, weight_kg=weight_kg, birth_weight_kg=birth_weight_kg
        ),
        next_sleep=insights.predict_next_sleep(sleeps, now, corrected_days),
        intake=insights.intake_assessment(
            [f for f in feeds if f.start >= day_ago], weight_kg, corrected_days
        ),
        diapers=diapers,
        growth=percentiles,
        weight_velocity=velocity,
        bedtime=insights.bedtime_analysis(
            [s for s in all_sleeps if s.start >= bedtime_since and s.end is not None],
            now.tzinfo or UTC,
        ),
        next_breast=next_breast(last_breast),
        upcoming_milestones=_upcoming(milestones, logged_milestones),
        upcoming_vaccines=_upcoming(vaccines, logged_vaccines),
    )
