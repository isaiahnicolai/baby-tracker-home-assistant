"""Sensors this fork adds: what Baby Tracker 1.x showed beyond Will's integration.

Each keeps its 1.x key (the end of its unique ID), so a 1.x install's entity IDs carry over (see
legacy.py). They read the figures ``extras.py`` works out on each refresh; the ones that count
time since something re-evaluate every minute as well.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, override

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfTime, UnitOfVolume
from homeassistant.core import callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM
from pybabytracker import (
    Diaper,
    DoctorVisit,
    Formula,
    Milestone,
    Nursing,
    OtherActivity,
    Pumped,
    Record,
    Sleep,
    Vaccine,
)

from .coordinator import BabyData, BabyTrackerCoordinator, BabyTrackerData
from .entity import BabyTrackerAccountEntity, BabyTrackerBabyEntity
from .extras import (
    ML_PER_OZ,
    SUMMARY_DAYS,
    BabyExtras,
    age_days,
    feeding_threshold_hours,
)

# How long since the last feed, in minutes, for each status label (1.x's).
FEEDING_STATUSES = (
    (30, "Recently fed"),
    (120, "Fed recently"),
    (180, "Due for feeding soon"),
    (210, "Feeding due very soon"),
    (240, "Feeding overdue"),
)
FEEDING_STATUS_MAX = "Feeding critically overdue"
NEEDS_FEEDING_MINUTES = 180

CLOCK_TICK = timedelta(minutes=1)

FEED_KINDS = ((Nursing, "Nursing"), (Formula, "Formula"), (Pumped, "Pumped"))


def _note(record: Record | None) -> dict[str, Any]:
    note: object = record.note if record is not None else None
    return {"note": note} if isinstance(note, str) and note else {}


def _time(record: Record | None) -> datetime | None:
    return record.time if record is not None else None


def _window() -> dict[str, Any]:
    return {"window_days": SUMMARY_DAYS}


def _oz(ml: float) -> float:
    return round(ml / ML_PER_OZ, 1)


def _minutes_since(record: Record | None, now: datetime) -> int | None:
    time = _time(record)
    if time is None:
        return None
    return max(int((now - time).total_seconds() // 60), 0)


def _friendly(minutes: int) -> str:
    hours, rest = divmod(minutes, 60)
    if hours == 0:
        return "1 minute ago" if rest == 1 else f"{rest} minutes ago"
    if hours == 1:
        return f"1 hour and {rest} minutes ago"
    return f"{hours} hours and {rest} minutes ago"


def _feed_kind(record: Record | None) -> str | None:
    return next((name for kind, name in FEED_KINDS if isinstance(record, kind)), None)


@dataclass(frozen=True, slots=True)
class Context:
    """What a sensor's functions read: the baby's data, its extras, and the time."""

    baby: BabyData
    extras: BabyExtras
    now: datetime


@dataclass(frozen=True, kw_only=True)
class ExtraSensorDescription(SensorEntityDescription):
    """One of this fork's per-baby sensors."""

    value_fn: Callable[[Context], Any]
    attributes_fn: Callable[[Context], dict[str, Any]] = lambda _: {}
    # Counts time since something, so it re-evaluates every minute between refreshes.
    ticks: bool = False
    # Shown in fluid ounces where Home Assistant uses US customary units.
    volume: bool = False


# --- the baby ------------------------------------------------------------------------------------


def _age_text(days: int | None) -> str | None:
    if days is None:
        return None
    if days < 30:
        return "1 day" if days == 1 else f"{days} days"
    if days < 365:
        return "1 month" if days < 60 else f"{days // 30} months"
    years, months = days // 365, (days % 365) // 30
    if months:
        return f"{years}y {months}m"
    return "1 year" if years == 1 else f"{years} years"


def _info_attributes(ctx: Context) -> dict[str, Any]:
    baby = ctx.extras.baby
    if baby is None:
        return {}
    days = age_days(baby, ctx.now.date())
    attrs: dict[str, Any] = {
        "name": baby.name,
        "date_of_birth": baby.dob,
        "due_date": baby.due_day,
        "gender": None if baby.gender is None else ("Male" if baby.gender else "Female"),
        "baby_id": baby.object_id,
    }
    if days is not None:
        attrs |= {"age_days": days, "age_weeks": days // 7, "age_months": days // 30}
    return attrs


# --- feeds ---------------------------------------------------------------------------------------


def _since_feed_attributes(ctx: Context) -> dict[str, Any]:
    minutes = _minutes_since(ctx.baby.feed, ctx.now)
    if minutes is None:
        return {}
    status = next(
        (label for limit, label in FEEDING_STATUSES if minutes < limit), FEEDING_STATUS_MAX
    )
    return {
        "last_feeding_time": _time(ctx.baby.feed),
        "last_feeding_type": _feed_kind(ctx.baby.feed),
        "total_minutes": minutes,
        "friendly_time": _friendly(minutes),
        "feeding_status": status,
        "needs_feeding": minutes >= NEEDS_FEEDING_MINUTES,
    }


def _feeding_timer(ctx: Context) -> tuple[int, str, float, datetime] | None:
    """(minutes left, status, threshold hours, when due), or None without a feed."""
    fed = _time(ctx.baby.feed)
    if fed is None:
        return None
    hours = feeding_threshold_hours(age_days(ctx.extras.baby, ctx.now.date()))
    due = fed + timedelta(hours=hours)
    left = int((due - ctx.now).total_seconds() // 60)
    status = "ok" if left > 30 else "soon" if left > 0 else "overdue"
    return left, status, hours, due


def _feeding_timer_attributes(ctx: Context) -> dict[str, Any]:
    timer = _feeding_timer(ctx)
    if timer is None:
        return {}
    _, status, hours, due = timer
    since = (ctx.now - due).total_seconds() / 3600 + hours
    return {
        "status": status,
        "threshold_hours": hours,
        "hours_since_last": round(since, 2),
        "next_feeding_time": due,
    }


def _week_feed_attributes(ctx: Context) -> dict[str, Any]:
    week = ctx.extras.week
    return {
        "nursing_count": week.nursing_count,
        "formula_count": week.formula_count,
        "pumped_count": week.pumped_count,
        "bottle_feedings": week.bottle_count,
        "avg_feedings_per_day": week.per_day(week.totals.feeds),
    } | _window()


def _week_nursing_attributes(ctx: Context) -> dict[str, Any]:
    week = ctx.extras.week
    return {
        "left_minutes": week.left_minutes,
        "right_minutes": week.right_minutes,
        "avg_nursing_minutes_per_day": week.per_day(week.totals.nursing_minutes),
    } | _window()


def _week_bottle_attributes(ctx: Context) -> dict[str, Any]:
    week = ctx.extras.week
    return {
        "formula_amount_ml": round(week.formula_ml, 1),
        "pumped_amount_ml": round(week.pumped_ml, 1),
        "avg_bottle_ml_per_day": week.per_day(week.bottle_ml),
        "bottle_amount_oz": _oz(week.bottle_ml),
        "formula_amount_oz": _oz(week.formula_ml),
        "pumped_amount_oz": _oz(week.pumped_ml),
        "avg_bottle_oz_per_day": week.per_day(_oz(week.bottle_ml)),
        "bottle_feedings": week.bottle_count,
    } | _window()


def _daily_summary_attributes(ctx: Context) -> dict[str, Any]:
    today = ctx.baby.today
    return {
        "formula_oz": _oz(today.bottle_milliliters),
        "bottle_ml": round(today.bottle_milliliters, 1),
        "nursing_minutes": today.nursing_minutes,
        "diaper_count": today.diapers,
        "sleep_hours": round(ctx.extras.today_sleep_minutes / 60, 1),
        "window": "today",
    }


# --- diapers -------------------------------------------------------------------------------------


def _poopy_attributes(ctx: Context) -> dict[str, Any]:
    week = ctx.extras.week
    last = _time(ctx.extras.last_dirty_diaper)
    return {
        "poopy_streak": week.poopy_streak,
        "avg_poopy_per_day": week.per_day(week.totals.dirty + week.totals.mixed),
        "last_poopy_time": last,
        "hours_since_last_poopy": (
            round((ctx.now - last).total_seconds() / 3600, 1) if last is not None else None
        ),
    } | _window()


def _wet_attributes(ctx: Context) -> dict[str, Any]:
    week = ctx.extras.week
    return {
        "avg_wet_per_day": week.per_day(week.totals.wet + week.totals.mixed),
        "pee_color_distribution": dict(week.pee_colors),
    } | _window()


# --- other records -------------------------------------------------------------------------------


def _bath_attributes(ctx: Context) -> dict[str, Any]:
    record = ctx.extras.last_bath
    if record is None:
        return {}
    kind = record.activity_name if isinstance(record, OtherActivity) else None
    return {"bath_type": kind or "Bath"} | _note(record)


def _milestone_attributes(ctx: Context) -> dict[str, Any]:
    record = ctx.extras.last_milestone
    if not isinstance(record, Milestone):
        return {}
    return {
        "time": record.time,
        "milestone_name": record.milestone_name,
        "milestone_selection_id": record.milestone_selection_id,
    } | _note(record)


def _vaccine_attributes(ctx: Context) -> dict[str, Any]:
    record = ctx.extras.last_vaccine
    if not isinstance(record, Vaccine):
        return {}
    return {"time": record.time, "vaccine_name": record.vaccine_name, "vacc_id": record.vacc_id} | (
        _note(record)
    )


def _doctor_visit_attributes(ctx: Context) -> dict[str, Any]:
    record = ctx.extras.last_doctor_visit
    if not isinstance(record, DoctorVisit):
        return {}
    return {
        "is_appointment": bool(record.is_appointment),
        "visit_type": record.visit_type,
        "symptom": record.symptom,
        "doctor_note": record.doctor_note,
    } | _note(record)


def _activity_attributes(ctx: Context) -> dict[str, Any]:
    record = ctx.extras.last_activity
    if not isinstance(record, OtherActivity):
        return {}
    return {"time": record.time, "duration": record.duration} | _note(record)


def _record_label(record: Record) -> str:
    if isinstance(record, Diaper):
        return "Diaper"
    if isinstance(record, Sleep):
        return "Sleep"
    if isinstance(record, OtherActivity):
        return record.activity_name or "Activity"
    return _feed_kind(record) or record.record_type


def _recent_attributes(ctx: Context) -> dict[str, Any]:
    return {
        "records": [
            {
                "kind": _record_label(record),
                "record_type": record.record_type,
                "object_id": record.object_id,
                "time": record.time.isoformat() if record.time is not None else None,
            }
            | _note(record)
            for record in ctx.extras.recent
        ]
    }


def _pump_summary_attributes(ctx: Context) -> dict[str, Any]:
    pump = ctx.extras.pump
    sessions = pump.sessions
    return {
        "total_sessions": sessions,
        "total_duration": pump.minutes,
        "avg_amount_per_session_ml": round(pump.milliliters / sessions, 1) if sessions else 0,
        "avg_duration_per_session": round(pump.minutes / sessions, 1) if sessions else 0,
        "sessions_per_day": round(sessions / SUMMARY_DAYS, 1),
    } | _window()


_COUNT = {"state_class": SensorStateClass.MEASUREMENT}
_MINUTES = {
    "device_class": SensorDeviceClass.DURATION,
    "state_class": SensorStateClass.MEASUREMENT,
    "native_unit_of_measurement": UnitOfTime.MINUTES,
}
# volume_storage, not volume: an amount to average and graph, not a meter reading.
_MILLILITERS = {
    "device_class": SensorDeviceClass.VOLUME_STORAGE,
    "state_class": SensorStateClass.MEASUREMENT,
    "native_unit_of_measurement": UnitOfVolume.MILLILITERS,
    "suggested_display_precision": 1,
    "volume": True,
}

EXTRA_BABY_SENSORS: tuple[ExtraSensorDescription, ...] = (
    ExtraSensorDescription(
        key="baby_info",
        translation_key="baby_info",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda ctx: _age_text(age_days(ctx.extras.baby, ctx.now.date())),
        attributes_fn=_info_attributes,
    ),
    ExtraSensorDescription(
        key="time_since_last_feeding",
        translation_key="time_since_last_feeding",
        value_fn=lambda ctx: _minutes_since(ctx.baby.feed, ctx.now),
        attributes_fn=_since_feed_attributes,
        ticks=True,
        **_MINUTES,  # type: ignore[arg-type]
    ),
    ExtraSensorDescription(
        key="feeding_timer",
        translation_key="feeding_timer",
        value_fn=lambda ctx: timer[0] if (timer := _feeding_timer(ctx)) else None,
        attributes_fn=_feeding_timer_attributes,
        ticks=True,
        **_MINUTES,  # type: ignore[arg-type]
    ),
    ExtraSensorDescription(
        key="daily_summary",
        translation_key="daily_summary",
        value_fn=lambda ctx: ctx.baby.today.feeds,
        attributes_fn=_daily_summary_attributes,
        native_unit_of_measurement="feedings",
        **_COUNT,  # type: ignore[arg-type]
    ),
    ExtraSensorDescription(
        key="feeding_count",
        translation_key="feeding_count",
        value_fn=lambda ctx: ctx.extras.week.totals.feeds,
        attributes_fn=_week_feed_attributes,
        native_unit_of_measurement="feedings",
        **_COUNT,  # type: ignore[arg-type]
    ),
    ExtraSensorDescription(
        key="nursing_minutes",
        translation_key="nursing_minutes",
        value_fn=lambda ctx: ctx.extras.week.totals.nursing_minutes,
        attributes_fn=_week_nursing_attributes,
        **_MINUTES,  # type: ignore[arg-type]
    ),
    ExtraSensorDescription(
        key="bottle_ml",
        translation_key="bottle_ml",
        value_fn=lambda ctx: round(ctx.extras.week.bottle_ml, 1),
        attributes_fn=_week_bottle_attributes,
        **_MILLILITERS,  # type: ignore[arg-type]
    ),
    ExtraSensorDescription(
        key="diaper_count",
        translation_key="diaper_count",
        value_fn=lambda ctx: ctx.extras.week.totals.diapers,
        attributes_fn=lambda ctx: (
            {"avg_diapers_per_day": ctx.extras.week.per_day(ctx.extras.week.totals.diapers)}
            | _window()
        ),
        native_unit_of_measurement="diapers",
        **_COUNT,  # type: ignore[arg-type]
    ),
    ExtraSensorDescription(
        key="poopy_count",
        translation_key="poopy_count",
        value_fn=lambda ctx: ctx.extras.week.totals.dirty + ctx.extras.week.totals.mixed,
        attributes_fn=_poopy_attributes,
        native_unit_of_measurement="diapers",
        **_COUNT,  # type: ignore[arg-type]
    ),
    ExtraSensorDescription(
        key="wet_count",
        translation_key="wet_count",
        value_fn=lambda ctx: ctx.extras.week.totals.wet + ctx.extras.week.totals.mixed,
        attributes_fn=_wet_attributes,
        native_unit_of_measurement="diapers",
        **_COUNT,  # type: ignore[arg-type]
    ),
    ExtraSensorDescription(
        key="last_wet_diaper_time",
        translation_key="last_wet_diaper_time",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda ctx: _time(ctx.extras.last_wet_diaper),
        attributes_fn=lambda ctx: _note(ctx.extras.last_wet_diaper),
    ),
    ExtraSensorDescription(
        key="last_dirty_diaper_time",
        translation_key="last_dirty_diaper_time",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda ctx: _time(ctx.extras.last_dirty_diaper),
        attributes_fn=lambda ctx: _note(ctx.extras.last_dirty_diaper),
    ),
    # Named "Bath", not "Last bath": a bath logged as an activity also gets Will's per-type
    # sensor, "Last Bath". This one covers both kinds of bath record.
    ExtraSensorDescription(
        key="last_bath",
        translation_key="last_bath",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda ctx: _time(ctx.extras.last_bath),
        attributes_fn=_bath_attributes,
    ),
    ExtraSensorDescription(
        key="last_milestone",
        translation_key="last_milestone",
        value_fn=lambda ctx: (
            ctx.extras.last_milestone.milestone_name
            if isinstance(ctx.extras.last_milestone, Milestone)
            else None
        ),
        attributes_fn=_milestone_attributes,
    ),
    ExtraSensorDescription(
        key="last_doctor_visit",
        translation_key="last_doctor_visit",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda ctx: _time(ctx.extras.last_doctor_visit),
        attributes_fn=_doctor_visit_attributes,
    ),
    ExtraSensorDescription(
        key="last_vaccine",
        translation_key="last_vaccine",
        value_fn=lambda ctx: (
            ctx.extras.last_vaccine.vaccine_name
            if isinstance(ctx.extras.last_vaccine, Vaccine)
            else None
        ),
        attributes_fn=_vaccine_attributes,
    ),
    ExtraSensorDescription(
        key="last_activity",
        translation_key="latest_activity",
        value_fn=lambda ctx: (
            (ctx.extras.last_activity.activity_name or "Activity")
            if isinstance(ctx.extras.last_activity, OtherActivity)
            else None
        ),
        attributes_fn=_activity_attributes,
    ),
    ExtraSensorDescription(
        key="recent_entries",
        translation_key="recent_entries",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda ctx: (
            _record_label(ctx.extras.recent[0])[:255] if ctx.extras.recent else None
        ),
        attributes_fn=_recent_attributes,
    ),
    ExtraSensorDescription(
        key="pump_summary",
        translation_key="pump_summary",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda ctx: ctx.extras.pump.milliliters,
        attributes_fn=_pump_summary_attributes,
        **_MILLILITERS,  # type: ignore[arg-type]
    ),
)


def _use_ounces(coordinator: BabyTrackerCoordinator) -> bool:
    """Whether volumes show in fluid ounces: the 1.x entry's setting, else Home Assistant's."""
    chosen: object = coordinator.config_entry.data.get("unit_system")
    if chosen in ("imperial", "metric"):
        return chosen == "imperial"
    return coordinator.hass.config.units is US_CUSTOMARY_SYSTEM


class _Ticking(SensorEntity):
    """Re-evaluates every minute while added, when ``_ticks`` says so.

    A tick writes only a changed state or changed attributes, so an idle minute records nothing.
    """

    _ticks = False
    _written: tuple[Any, Mapping[str, Any] | None] | None = None

    @override
    async def async_added_to_hass(self) -> None:
        """Start the minute tick."""
        await super().async_added_to_hass()
        if self._ticks:
            self.async_on_remove(async_track_time_interval(self.hass, self._async_tick, CLOCK_TICK))

    @callback
    def _async_tick(self, _now: datetime) -> None:
        if (self.native_value, self.extra_state_attributes) != self._written:
            self.async_write_ha_state()

    @override
    def _async_write_ha_state(self) -> None:
        self._written = (self.native_value, self.extra_state_attributes)
        super()._async_write_ha_state()


class BabyTrackerExtraSensor(BabyTrackerBabyEntity, _Ticking):
    """One of this fork's per-baby sensors."""

    entity_description: ExtraSensorDescription

    def __init__(
        self,
        coordinator: BabyTrackerCoordinator,
        description: ExtraSensorDescription,
        baby_id: str,
    ) -> None:
        """Set up the sensor for one baby."""
        super().__init__(coordinator, description, baby_id)
        self._ticks = description.ticks
        if description.volume and _use_ounces(coordinator):
            self._attr_suggested_unit_of_measurement = UnitOfVolume.FLUID_OUNCES

    def _figures(self) -> Context | None:
        baby = self._baby
        extras = self.coordinator.data.extras.get(self._baby_id)
        if baby is None or extras is None:
            return None
        return Context(baby, extras, dt_util.now())

    @property
    @override
    def native_value(self) -> Any:
        """Return the sensor's value."""
        ctx = self._figures()
        return self.entity_description.value_fn(ctx) if ctx is not None else None

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the sensor's attributes."""
        ctx = self._figures()
        return self.entity_description.attributes_fn(ctx) if ctx is not None else {}


# --- the account ---------------------------------------------------------------------------------


@dataclass(frozen=True, kw_only=True)
class ExtraAccountSensorDescription(SensorEntityDescription):
    """One of this fork's account sensors."""

    value_fn: Callable[[BabyTrackerData], Any]
    attributes_fn: Callable[[BabyTrackerData], dict[str, Any]] = lambda _: {}
    volume: bool = False


def _named(data: BabyTrackerData, baby_id: str) -> str:
    return data.babies[baby_id].name or baby_id


def _asleep(data: BabyTrackerData) -> list[str]:
    return [_named(data, i) for i, baby in data.babies.items() if baby.running_sleep is not None]


def _last_fed(data: BabyTrackerData) -> tuple[str, datetime] | None:
    fed = [
        (_named(data, baby_id), baby.feed.time)
        for baby_id, baby in data.babies.items()
        if baby.feed is not None and baby.feed.time is not None
    ]
    return max(fed, key=lambda item: item[1]) if fed else None


EXTRA_ACCOUNT_SENSORS: tuple[ExtraAccountSensorDescription, ...] = (
    ExtraAccountSensorDescription(
        key="babies_asleep",
        translation_key="babies_asleep",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="babies",
        value_fn=lambda data: len(_asleep(data)),
        attributes_fn=lambda data: {"babies": _asleep(data)},
    ),
    ExtraAccountSensorDescription(
        key="feeds_today",
        translation_key="account_feeds_today",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="feedings",
        value_fn=lambda data: sum(baby.today.feeds for baby in data.babies.values()),
        attributes_fn=lambda data: {
            "per_baby": {_named(data, i): baby.today.feeds for i, baby in data.babies.items()},
            "window": "today",
        },
    ),
    ExtraAccountSensorDescription(
        key="last_fed_baby",
        translation_key="last_fed_baby",
        value_fn=lambda data: last[0] if (last := _last_fed(data)) else None,
        attributes_fn=lambda data: {"time": last[1] if (last := _last_fed(data)) else None},
    ),
    ExtraAccountSensorDescription(
        key="pumped_milk_inventory",
        translation_key="pumped_milk_inventory",
        device_class=SensorDeviceClass.VOLUME_STORAGE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfVolume.MILLILITERS,
        suggested_display_precision=1,
        volume=True,
        value_fn=lambda data: data.account.inventory_ml,
        attributes_fn=lambda data: {
            "pumped_ml": data.account.pumped_ml,
            "fed_ml": data.account.fed_ml,
        },
    ),
)


class BabyTrackerExtraAccountSensor(BabyTrackerAccountEntity, SensorEntity):
    """One of this fork's account sensors."""

    entity_description: ExtraAccountSensorDescription

    def __init__(
        self, coordinator: BabyTrackerCoordinator, description: ExtraAccountSensorDescription
    ) -> None:
        """Set up the sensor."""
        super().__init__(coordinator, description)
        if description.volume and _use_ounces(coordinator):
            self._attr_suggested_unit_of_measurement = UnitOfVolume.FLUID_OUNCES

    @property
    @override
    def native_value(self) -> Any:
        """Return the sensor's value."""
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the sensor's attributes."""
        return self.entity_description.attributes_fn(self.coordinator.data)
