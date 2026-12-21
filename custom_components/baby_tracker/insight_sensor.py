"""Sensors for the insights 1.x showed: predictions, intake, diapers, growth, bedtime, breast side.

They read the ``BabyInsights`` that predictions.py works out on each refresh, and keep their 1.x
keys so a 1.x install's entity IDs carry over. Attributes hold times as ISO text, as 1.x's did,
so templates written for 1.x keep working.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTime, UnitOfVolume

from .coordinator import BabyTrackerData
from .extra_sensor import Context, ExtraAccountSensorDescription, ExtraSensorDescription
from .predictions import BabyInsights, Upcoming

INTAKE_STATUSES = ["low", "ok", "high", "unknown"]
DIAPER_STATUSES = ["ok", "low", "unknown"]
BREAST_SIDES = ["left", "right", "unknown"]
UPCOMING_LISTED = 10


def _insights(ctx: Context) -> BabyInsights | None:
    return ctx.extras.insights


def _round(value: float | None, digits: int) -> float | None:
    return round(value, digits) if value is not None else None


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _part(ctx: Context, name: str) -> Any:
    found = _insights(ctx)
    return _PARTS[name](found) if found is not None else None


# Each part of the insights by name, read by attribute so mypy checks every one.
_PARTS: dict[str, Callable[[BabyInsights], Any]] = {
    "age": lambda found: found.age,
    "next_feed": lambda found: found.next_feed,
    "next_sleep": lambda found: found.next_sleep,
    "intake": lambda found: found.intake,
    "diapers": lambda found: found.diapers,
    "growth": lambda found: found.growth,
    "weight_velocity": lambda found: found.weight_velocity,
    "bedtime": lambda found: found.bedtime,
    "next_breast": lambda found: found.next_breast,
    "upcoming_milestones": lambda found: found.upcoming_milestones,
    "upcoming_vaccines": lambda found: found.upcoming_vaccines,
}


# --- feeds and sleep -----------------------------------------------------------------------------


def _next_feed_attributes(ctx: Context) -> dict[str, Any]:
    feed = _part(ctx, "next_feed")
    if feed is None:
        return {}
    return {
        "interval_hours": _round(feed.interval_hours, 2),
        "basis": feed.basis,
        "sample_count": feed.sample_count,
        "bucket": feed.bucket,
        "last_feed_at": _iso(feed.last_feed_at),
        "max_gap_hours": feed.max_gap_hours,
        "wake_by": _iso(feed.wake_by),
        "overdue": feed.overdue,
    }


def _next_sleep_attributes(ctx: Context) -> dict[str, Any]:
    sleep = _part(ctx, "next_sleep")
    if sleep is None:
        return {}
    return {
        "awake_since": _iso(sleep.awake_since),
        "wake_window_hours": _round(sleep.wake_window_hours, 2),
        "window_min_hours": sleep.window_min_hours,
        "window_max_hours": sleep.window_max_hours,
        "max_awake_hours": sleep.max_awake_hours,
        "basis": sleep.basis,
        "sample_count": sleep.sample_count,
        "bucket": sleep.bucket,
        "overdue": sleep.overdue,
    }


def _expected_wake(ctx: Context) -> datetime | None:
    sleep = _part(ctx, "next_sleep")
    return sleep.expected_wake_at if sleep is not None and sleep.is_asleep else None


def _expected_wake_attributes(ctx: Context) -> dict[str, Any]:
    sleep = _part(ctx, "next_sleep")
    if sleep is None:
        return {}
    return {
        "asleep_since": _iso(sleep.asleep_since),
        "basis": sleep.basis,
        "sample_count": sleep.sample_count,
        "bucket": sleep.bucket,
    }


def _intake_attributes(ctx: Context) -> dict[str, Any]:
    intake = _part(ctx, "intake")
    if intake is None:
        return {}
    return {
        "expected_min_ml": intake.expected_min_ml,
        "expected_max_ml": intake.expected_max_ml,
        "status": intake.status,
        "reason": intake.reason,
        "bottle_feeds": intake.bottle_feeds,
        "nursing_feeds": intake.nursing_feeds,
        "ml_per_kg": _round(intake.ml_per_kg, 1),
    }


def _diaper_attributes(ctx: Context) -> dict[str, Any]:
    diapers = _part(ctx, "diapers")
    if diapers is None:
        return {}
    return {
        "wet_count": diapers.wet_count,
        "dirty_count": diapers.dirty_count,
        "expected_min_wet": diapers.expected_min_wet,
        "note": diapers.note,
    }


# --- growth and age ------------------------------------------------------------------------------


def _percentile(kind: str) -> ExtraSensorDescription:
    def measured(ctx: Context) -> Any:
        growth = _part(ctx, "growth")
        return growth.get(kind) if growth else None

    def attributes(ctx: Context) -> dict[str, Any]:
        found = measured(ctx)
        if found is None:
            return {}
        result = found.percentile
        return {
            "z": _round(result.z, 2),
            "p3": _round(result.p3, 2),
            "p50": _round(result.p50, 2),
            "p97": _round(result.p97, 2),
            "measured_at": _iso(found.measured_at),
            "age_months": _round(result.age_months, 2),
        }

    return ExtraSensorDescription(
        key=f"{kind}_percentile",
        translation_key=f"{kind}_percentile",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        suggested_display_precision=0,
        value_fn=lambda ctx: _round(f.percentile.percentile, 1) if (f := measured(ctx)) else None,
        attributes_fn=attributes,
    )


def _weight_gain_attributes(ctx: Context) -> dict[str, Any]:
    velocity = _part(ctx, "weight_velocity")
    if velocity is None:
        return {}
    return {
        "status": velocity.status,
        "expected_min": velocity.expected_min,
        "expected_max": velocity.expected_max,
        "span_days": _round(velocity.span_days, 1),
        "from_at": _iso(velocity.from_at),
        "to_at": _iso(velocity.to_at),
        "reason": velocity.reason,
    }


def _age_attributes(ctx: Context) -> dict[str, Any]:
    age = _part(ctx, "age")
    if age is None:
        return {}
    return {
        "chronological_days": age.chronological_days,
        "corrected_months": _round(age.corrected_months, 2),
        "premature": age.premature,
        "correction_applied": age.correction_applied,
        "gestation_days": age.gestation_days,
    }


# --- bedtime, breast, upcoming -------------------------------------------------------------------


def _bedtime_attributes(ctx: Context) -> dict[str, Any]:
    bedtime = _part(ctx, "bedtime")
    if bedtime is None:
        return {}
    return {
        "avg_wake_time": bedtime.avg_wake_time,
        "avg_sleep_duration_hours": bedtime.avg_sleep_duration_hours,
        "avg_bedtime_minutes": bedtime.avg_bedtime_minutes,
        "avg_wake_time_minutes": bedtime.avg_wake_time_minutes,
        "days_analyzed": bedtime.days_analyzed,
        "per_day": [
            {
                "date": night.date,
                "bedtime": night.bedtime,
                "bedtime_minutes": night.bedtime_minutes,
                "wake_time": night.wake_time,
                "wake_time_minutes": night.wake_time_minutes,
                "duration_hours": night.duration_hours,
            }
            for night in bedtime.per_day
        ],
    }


def _breast_attributes(ctx: Context) -> dict[str, Any]:
    breast = _part(ctx, "next_breast")
    if breast is None:
        return {}
    return {
        "last_side": breast.last_side,
        "last_type": breast.last_type,
        "last_time": _iso(breast.last_time),
    }


def _upcoming(name: str) -> ExtraSensorDescription:
    def items(ctx: Context) -> tuple[Upcoming, ...]:
        return _part(ctx, name) or ()

    def attributes(ctx: Context) -> dict[str, Any]:
        listed = items(ctx)
        if not listed:
            return {}
        return {
            "for_age_months": listed[0].for_age_months,
            "count": len(listed),
            "upcoming": [
                {"name": item.name, "for_age_months": item.for_age_months}
                for item in listed[:UPCOMING_LISTED]
            ],
        }

    return ExtraSensorDescription(
        key=name,
        translation_key=name,
        value_fn=lambda ctx: listed[0].name[:255] if (listed := items(ctx)) else None,
        attributes_fn=attributes,
    )


_HOURS = {
    "device_class": SensorDeviceClass.DURATION,
    "state_class": SensorStateClass.MEASUREMENT,
    "native_unit_of_measurement": UnitOfTime.HOURS,
    "suggested_display_precision": 1,
}

INSIGHT_BABY_SENSORS: tuple[ExtraSensorDescription, ...] = (
    ExtraSensorDescription(
        key="next_feed",
        translation_key="next_feed",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda ctx: f.predicted_at if (f := _part(ctx, "next_feed")) else None,
        attributes_fn=_next_feed_attributes,
    ),
    ExtraSensorDescription(
        key="feed_interval",
        translation_key="feed_interval",
        value_fn=lambda ctx: (
            _round(f.interval_hours, 2) if (f := _part(ctx, "next_feed")) else None
        ),
        attributes_fn=lambda ctx: (
            {"basis": f.basis, "sample_count": f.sample_count, "bucket": f.bucket}
            if (f := _part(ctx, "next_feed"))
            else {}
        ),
        **_HOURS,  # type: ignore[arg-type]
    ),
    ExtraSensorDescription(
        key="next_sleep",
        translation_key="next_sleep",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda ctx: (
            s.next_sleep_at if (s := _part(ctx, "next_sleep")) and not s.is_asleep else None
        ),
        attributes_fn=_next_sleep_attributes,
    ),
    ExtraSensorDescription(
        key="expected_wake",
        translation_key="expected_wake",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=_expected_wake,
        attributes_fn=_expected_wake_attributes,
    ),
    ExtraSensorDescription(
        key="wake_window",
        translation_key="wake_window",
        value_fn=lambda ctx: (
            _round(s.wake_window_hours, 2) if (s := _part(ctx, "next_sleep")) else None
        ),
        attributes_fn=lambda ctx: (
            {
                "window_min_hours": s.window_min_hours,
                "window_max_hours": s.window_max_hours,
                "basis": s.basis,
            }
            if (s := _part(ctx, "next_sleep"))
            else {}
        ),
        **_HOURS,  # type: ignore[arg-type]
    ),
    ExtraSensorDescription(
        key="intake_24h",
        translation_key="intake_24h",
        device_class=SensorDeviceClass.VOLUME_STORAGE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfVolume.MILLILITERS,
        suggested_display_precision=1,
        volume=True,
        value_fn=lambda ctx: _round(i.actual_ml, 1) if (i := _part(ctx, "intake")) else None,
        attributes_fn=_intake_attributes,
    ),
    ExtraSensorDescription(
        key="intake_status",
        translation_key="intake_status",
        device_class=SensorDeviceClass.ENUM,
        options=INTAKE_STATUSES,
        value_fn=lambda ctx: (
            i.status if (i := _part(ctx, "intake")) and i.status in INTAKE_STATUSES else None
        ),
        attributes_fn=lambda ctx: {"reason": i.reason} if (i := _part(ctx, "intake")) else {},
    ),
    ExtraSensorDescription(
        key="diaper_adequacy",
        translation_key="diaper_adequacy",
        device_class=SensorDeviceClass.ENUM,
        options=DIAPER_STATUSES,
        value_fn=lambda ctx: (
            d.status if (d := _part(ctx, "diapers")) and d.status in DIAPER_STATUSES else None
        ),
        attributes_fn=_diaper_attributes,
    ),
    _percentile("weight"),
    _percentile("length"),
    _percentile("head"),
    ExtraSensorDescription(
        key="weight_gain",
        translation_key="weight_gain",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="g/d",
        suggested_display_precision=0,
        value_fn=lambda ctx: (
            _round(v.grams_per_day, 1) if (v := _part(ctx, "weight_velocity")) else None
        ),
        attributes_fn=_weight_gain_attributes,
    ),
    ExtraSensorDescription(
        key="corrected_age",
        translation_key="corrected_age",
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfTime.DAYS,
        value_fn=lambda ctx: a.corrected_days if (a := _part(ctx, "age")) else None,
        attributes_fn=_age_attributes,
    ),
    ExtraSensorDescription(
        key="bedtime_analysis",
        translation_key="bedtime_analysis",
        value_fn=lambda ctx: b.avg_bedtime if (b := _part(ctx, "bedtime")) else None,
        attributes_fn=_bedtime_attributes,
    ),
    ExtraSensorDescription(
        key="next_breast",
        translation_key="next_breast",
        device_class=SensorDeviceClass.ENUM,
        options=BREAST_SIDES,
        value_fn=lambda ctx: b.next_side if (b := _part(ctx, "next_breast")) else None,
        attributes_fn=_breast_attributes,
    ),
    _upcoming("upcoming_milestones"),
    _upcoming("upcoming_vaccines"),
)


# --- the account ---------------------------------------------------------------------------------


def _next_feeds(data: BabyTrackerData) -> dict[str, datetime]:
    """Return each baby's predicted next feed, by name, for the babies with one."""
    found: dict[str, datetime] = {}
    for baby_id, extras in data.extras.items():
        predicted = extras.insights.next_feed.predicted_at if extras.insights else None
        baby = data.babies.get(baby_id)
        if predicted is not None and baby is not None:
            found[baby.name or baby_id] = predicted
    return found


def _soonest(data: BabyTrackerData) -> tuple[str, datetime] | None:
    found = _next_feeds(data)
    return min(found.items(), key=lambda item: item[1]) if found else None


INSIGHT_ACCOUNT_SENSORS: tuple[ExtraAccountSensorDescription, ...] = (
    ExtraAccountSensorDescription(
        key="next_feed_due",
        translation_key="next_feed_due",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda data: soonest[1] if (soonest := _soonest(data)) else None,
        attributes_fn=lambda data: {
            "baby": soonest[0] if (soonest := _soonest(data)) else None,
            "predictions": {name: time.isoformat() for name, time in _next_feeds(data).items()},
        },
    ),
    ExtraAccountSensorDescription(
        key="next_feed_baby",
        translation_key="next_feed_baby",
        value_fn=lambda data: soonest[0] if (soonest := _soonest(data)) else None,
        attributes_fn=lambda data: {
            "predicted_at": soonest[1].isoformat() if (soonest := _soonest(data)) else None
        },
    ),
)
