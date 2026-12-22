"""Fork: Baby Tracker 1.x's alerts, night mode, nursing and sleep source binary sensors.

Each alert is a plain function of a baby's data, its extras, the options and the time, so the
rules can be tested without Home Assistant. An alert can be dismissed (the dismiss_alert action):
it then stays off until its condition clears and comes back.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, override

from homeassistant.components.binary_sensor import (
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.components.binary_sensor.const import BinarySensorDeviceClass
from homeassistant.const import EntityCategory, UnitOfTemperature
from homeassistant.core import callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey
from pybabytracker import UNIT_CELSIUS

from .coordinator import BabyData, BabyTrackerCoordinator, temperature_reading
from .entity import BabyTrackerBabyEntity
from .extras import FEEDING_THRESHOLDS, BabyExtras, age_days
from .fork_options import (
    CONF_FEEDING_OVERDUE_HOURS,
    CONF_LOW_WET_MINIMUM,
    CONF_NIGHT_END_HOUR,
    CONF_NIGHT_START_HOUR,
    DEFAULT_LOW_WET_MINIMUM,
    DEFAULT_NIGHT_END_HOUR,
    DEFAULT_NIGHT_START_HOUR,
    fever_threshold,
    hour_option,
    number_option,
)
from .tracking import tracked_groups

CLOCK_TICK = timedelta(minutes=1)

# By age in days (inclusive): hours without a poop, and hours of one sleep, before an alert.
NO_POOP_THRESHOLDS: tuple[tuple[int, int, float], ...] = (
    (0, 42, 24),
    (43, 180, 48),
    (181, 99999, 72),
)
LONG_SLEEP_THRESHOLDS: tuple[tuple[int, int, float], ...] = (
    (0, 30, 4.0),
    (31, 90, 6.0),
    (91, 180, 8.0),
    (181, 99999, 12.0),
)
LOW_WET_CHECK_HOUR = 20  # the wet diaper count is judged from 8 PM
LOW_WET_MIN_AGE_DAYS = 3
FEVER_WINDOW = timedelta(hours=24)  # an older reading says nothing about now
WAKE_OVERDUE_GRACE = timedelta(minutes=30)

REASON_NOT_TRACKED = "not_tracked"

# The alert entities of every entry, by entity ID, for the dismiss actions.
DATA_ALERTS: HassKey[dict[str, BabyTrackerAlert]] = HassKey("baby_tracker_alerts")


@dataclass(frozen=True, slots=True)
class AlertContext:
    """What an alert reads."""

    baby: BabyData
    extras: BabyExtras
    options: Mapping[str, Any]
    now: datetime
    temperature_unit: str = UnitOfTemperature.FAHRENHEIT

    @property
    def age_days(self) -> int | None:
        """Return the baby's age in days, or None without a birth date."""
        return age_days(self.extras.baby, self.now.date())


@dataclass(frozen=True, slots=True)
class Verdict:
    """An alert's condition, and what it was measured against."""

    on: bool
    value: Any = None
    threshold: Any = None
    bracket: str | None = None
    attributes: Mapping[str, Any] = field(default_factory=dict)


def _by_age(days: int | None, thresholds: tuple[tuple[int, int, float], ...]) -> tuple[float, str]:
    if days is None:
        return thresholds[0][2], f"0-{thresholds[0][1]}d"
    for low, high, value in thresholds:
        if low <= days <= high:
            return value, f"{low}-{high}d"
    last = thresholds[-1]
    return last[2], f"{last[0]}+d"


def _hours_since(moment: datetime | None, now: datetime) -> float | None:
    if moment is None:
        return None
    return max(0.0, (now - moment).total_seconds() / 3600)


def _iso(moment: datetime | None) -> str | None:
    return moment.isoformat() if moment is not None else None


def feeding_overdue(ctx: AlertContext) -> Verdict:
    """Return whether it's been too long since the last feed (by age, or the options' hours)."""
    custom = number_option(ctx.options, CONF_FEEDING_OVERDUE_HOURS, 0)
    if custom > 0:
        threshold, bracket = custom, "custom"
    else:
        threshold, bracket = _by_age(ctx.age_days, FEEDING_THRESHOLDS)
    hours = _hours_since(ctx.baby.feed.time if ctx.baby.feed else None, ctx.now)
    value = round(hours, 1) if hours is not None else None
    return Verdict(hours is not None and hours >= threshold, value, threshold, bracket)


def no_poop(ctx: AlertContext) -> Verdict:
    """Return whether it's been too long since the last dirty diaper, for the baby's age."""
    threshold, bracket = _by_age(ctx.age_days, NO_POOP_THRESHOLDS)
    last = ctx.extras.last_dirty_diaper
    hours = _hours_since(last.time if last is not None else None, ctx.now)
    value = round(hours, 1) if hours is not None else None
    return Verdict(hours is not None and hours >= threshold, value, threshold, bracket)


def low_wet_diapers(ctx: AlertContext) -> Verdict:
    """Return whether today's wet diapers are fewer than the minimum, judged from 8 PM."""
    minimum = int(number_option(ctx.options, CONF_LOW_WET_MINIMUM, DEFAULT_LOW_WET_MINIMUM))
    wet = ctx.baby.today.wet + ctx.baby.today.mixed
    days = ctx.age_days
    on = (
        dt_util.as_local(ctx.now).hour >= LOW_WET_CHECK_HOUR
        and days is not None
        and days > LOW_WET_MIN_AGE_DAYS
        and wet < minimum
    )
    return Verdict(on, wet, minimum, f">{LOW_WET_MIN_AGE_DAYS}d, after {LOW_WET_CHECK_HOUR}:00")


def fever(ctx: AlertContext) -> Verdict:
    """Return whether a temperature from the last day reached the fever threshold."""
    threshold = fever_threshold(ctx.options, ctx.temperature_unit)
    record = ctx.baby.temperature
    reading = temperature_reading(record)
    value: float | None = None
    if (
        reading is not None
        and record is not None
        and record.time is not None
        and ctx.now - record.time <= FEVER_WINDOW
    ):
        celsius = reading.value if reading.unit == UNIT_CELSIUS else (reading.value - 32) * 5 / 9
        value = round(
            celsius if ctx.temperature_unit == UnitOfTemperature.CELSIUS else celsius * 9 / 5 + 32,
            1,
        )
    return Verdict(value is not None and value >= threshold, value, threshold, "all ages")


def long_sleep(ctx: AlertContext) -> Verdict:
    """Return whether the running sleep has gone on too long for the baby's age."""
    threshold, bracket = _by_age(ctx.age_days, LONG_SLEEP_THRESHOLDS)
    sleep = ctx.baby.running_sleep
    hours = _hours_since(sleep.time if sleep is not None else None, ctx.now)
    value = round(hours, 1) if hours is not None else None
    return Verdict(hours is not None and hours >= threshold, value, threshold, bracket)


def intake_low(ctx: AlertContext) -> Verdict:
    """Return whether the last day's bottle milk is under the range for the baby's weight."""
    insights = ctx.extras.insights
    if insights is None:
        return Verdict(False)
    intake = insights.intake
    return Verdict(
        intake.status == "low", round(intake.actual_ml), intake.expected_min_ml, "ml in 24h"
    )


def feed_due(ctx: AlertContext) -> Verdict:
    """Return whether the predicted time of the next feed has passed."""
    insights = ctx.extras.insights
    due = insights.next_feed.predicted_at if insights is not None else None
    return Verdict(due is not None and ctx.now >= due, _iso(due))


def wake_to_feed(ctx: AlertContext) -> Verdict:
    """Return whether the longest sensible gap between feeds has passed."""
    insights = ctx.extras.insights
    if insights is None:
        return Verdict(False)
    feed = insights.next_feed
    by = feed.wake_by
    return Verdict(
        by is not None and ctx.now >= by, _iso(by), feed.max_gap_hours, "hours between feeds"
    )


def sleep_due(ctx: AlertContext) -> Verdict:
    """Return whether an awake baby has reached the end of the usual wake window."""
    insights = ctx.extras.insights
    if insights is None:
        return Verdict(False)
    sleep = insights.next_sleep
    due = sleep.next_sleep_at
    return Verdict(
        not sleep.is_asleep and due is not None and ctx.now >= due,
        _iso(due),
        sleep.wake_window_hours,
        "hours awake",
        {
            "next_sleep_at": _iso(due),
            "awake_since": _iso(sleep.awake_since),
            "wake_window_hours": sleep.wake_window_hours,
        },
    )


def wake_overdue(ctx: AlertContext) -> Verdict:
    """Return whether a sleep has run well past its usual length (nap running long)."""
    insights = ctx.extras.insights
    if insights is None:
        return Verdict(False)
    sleep = insights.next_sleep
    expected = sleep.expected_wake_at
    return Verdict(
        sleep.is_asleep and expected is not None and ctx.now >= expected + WAKE_OVERDUE_GRACE,
        _iso(expected),
        int(WAKE_OVERDUE_GRACE.total_seconds() // 60),
        "minutes past the expected wake time",
        {"expected_wake_at": _iso(expected), "asleep_since": _iso(sleep.asleep_since)},
    )


@dataclass(frozen=True, kw_only=True)
class AlertDescription(BinarySensorEntityDescription):
    """One alert: its rule, and the activity group it's about."""

    verdict_fn: Callable[[AlertContext], Verdict]
    group: str
    device_class: BinarySensorDeviceClass | None = BinarySensorDeviceClass.PROBLEM


def _alert(key: str, group: str, verdict_fn: Callable[[AlertContext], Verdict]) -> AlertDescription:
    return AlertDescription(key=key, translation_key=key, group=group, verdict_fn=verdict_fn)


ALERTS: tuple[AlertDescription, ...] = (
    _alert("feeding_overdue", "feeds", feeding_overdue),
    _alert("no_poop", "diapers", no_poop),
    _alert("low_wet_diapers", "diapers", low_wet_diapers),
    _alert("fever", "temperature", fever),
    _alert("long_sleep", "sleep", long_sleep),
    _alert("intake_low", "feeds", intake_low),
    _alert("feed_due", "feeds", feed_due),
    _alert("wake_to_feed", "feeds", wake_to_feed),
    _alert("sleep_due", "sleep", sleep_due),
    _alert("wake_overdue", "sleep", wake_overdue),
)


def night_hours(options: Mapping[str, Any]) -> tuple[int, int]:
    """Return the hours night starts and ends (7 PM and 7 AM unless changed)."""
    return (
        hour_option(options, CONF_NIGHT_START_HOUR, DEFAULT_NIGHT_START_HOUR),
        hour_option(options, CONF_NIGHT_END_HOUR, DEFAULT_NIGHT_END_HOUR),
    )


def is_night(hour: int, start: int, end: int) -> bool:
    """Return whether an hour is inside night hours, which can wrap past midnight."""
    if start <= end:
        return start <= hour < end
    return hour >= start or hour < end


class _Ticking(BabyTrackerBabyEntity, BinarySensorEntity):
    """A per-baby binary sensor that re-evaluates every minute, writing only a change."""

    _written: tuple[Any, Mapping[str, Any] | None] | None = None

    @override
    async def async_added_to_hass(self) -> None:
        """Start the minute tick."""
        await super().async_added_to_hass()
        self.async_on_remove(async_track_time_interval(self.hass, self._async_tick, CLOCK_TICK))

    @callback
    def _async_tick(self, _now: datetime) -> None:
        if (self.is_on, self.extra_state_attributes) != self._written:
            self.async_write_ha_state()

    @override
    def _async_write_ha_state(self) -> None:
        self._written = (self.is_on, self.extra_state_attributes)
        super()._async_write_ha_state()

    def _alert_context(self) -> AlertContext | None:
        baby = self._baby
        extras = self.coordinator.data.extras.get(self._baby_id)
        if baby is None or extras is None:
            return None
        return AlertContext(
            baby,
            extras,
            self.coordinator.config_entry.options,
            dt_util.now(),
            self.hass.config.units.temperature_unit,
        )


class BabyTrackerAlert(_Ticking):
    """A health alert for one baby. Off while the baby's activity isn't being logged."""

    entity_description: AlertDescription

    def __init__(
        self, coordinator: BabyTrackerCoordinator, description: AlertDescription, baby_id: str
    ) -> None:
        """Set up the alert."""
        super().__init__(coordinator, description, baby_id)
        self._dismissed = False

    @property
    def baby_id(self) -> str:
        """The baby the alert is about."""
        return self._baby_id

    @override
    async def async_added_to_hass(self) -> None:
        """Make the alert reachable by the dismiss actions."""
        await super().async_added_to_hass()
        alerts = self.hass.data.setdefault(DATA_ALERTS, {})
        alerts[self.entity_id] = self

        @callback
        def _forget() -> None:
            alerts.pop(self.entity_id, None)

        self.async_on_remove(_forget)

    def _evaluate(self) -> tuple[Verdict, bool]:
        """Return the verdict, and whether the alert's activity is not being tracked."""
        ctx = self._alert_context()
        if ctx is None:
            return Verdict(False), False
        groups, _ = tracked_groups(ctx.options, ctx.baby, ctx.extras, ctx.now)
        if self.entity_description.group not in groups:
            return Verdict(False), True
        return self.entity_description.verdict_fn(ctx), False

    @property
    @override
    def is_on(self) -> bool:
        """Return whether the alert is on: its condition holds and it wasn't dismissed."""
        verdict, _ = self._evaluate()
        if not verdict.on:
            # A new episode can be dismissed again.
            self._dismissed = False
            return False
        return not self._dismissed

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return what the alert was measured against."""
        verdict, quiet = self._evaluate()
        ctx = self._alert_context()
        return {
            **({"reason": REASON_NOT_TRACKED} if quiet else {}),
            "alert_type": self.entity_description.key,
            "threshold": verdict.threshold,
            "current_value": verdict.value,
            "baby_age_days": ctx.age_days if ctx is not None else None,
            "age_bracket": verdict.bracket,
            "dismissed": self._dismissed,
            "raw_condition": verdict.on,
            **verdict.attributes,
        }

    @callback
    def async_dismiss(self) -> bool:
        """Turn the alert off until its condition clears; return whether it was on."""
        if not self.is_on:
            return False
        self._dismissed = True
        self.async_write_ha_state()
        return True


NIGHT_MODE = BinarySensorEntityDescription(key="night_mode", translation_key="night_mode")
NURSING = BinarySensorEntityDescription(
    key="nursing", translation_key="nursing", device_class=BinarySensorDeviceClass.RUNNING
)
SLEEP_SOURCE_ACTIVE = BinarySensorEntityDescription(
    key="sleep_source_active",
    translation_key="sleep_source_active",
    entity_category=EntityCategory.DIAGNOSTIC,
)


class BabyTrackerNightModeSensor(_Ticking):
    """On while the baby sleeps during night hours."""

    @property
    @override
    def is_on(self) -> bool:
        """Return whether a sleep is running during night hours."""
        baby = self._baby
        if baby is None or baby.running_sleep is None:
            return False
        start, end = night_hours(self.coordinator.config_entry.options)
        return is_night(dt_util.now().hour, start, end)

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the night hours and the running sleep."""
        baby = self._baby
        sleep = baby.running_sleep if baby is not None else None
        start, end = night_hours(self.coordinator.config_entry.options)
        minutes = 0
        if sleep is not None and sleep.time is not None:
            minutes = int((dt_util.utcnow() - sleep.time).total_seconds() // 60)
        return {
            "sleep_start": _iso(sleep.time) if sleep is not None else None,
            "current_duration": minutes,
            "night_start_hour": start,
            "night_end_hour": end,
        }


class BabyTrackerNursingSensor(BabyTrackerBabyEntity, BinarySensorEntity):
    """On while Home Assistant's nursing timer runs for the baby."""

    @property
    @override
    def is_on(self) -> bool:
        """Return whether the nursing timer is running."""
        baby = self._baby
        return baby is not None and baby.nursing is not None

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the side and when the session started."""
        baby = self._baby
        timer = baby.nursing if baby is not None else None
        if timer is None:
            return {}
        return {"side": timer.side, "started_at": timer.started.isoformat()}


class BabyTrackerSleepSourceSensor(BabyTrackerBabyEntity, BinarySensorEntity):
    """On while the baby counts as asleep through its sleep source (an Owlet, a Snoo)."""

    def __init__(
        self,
        coordinator: BabyTrackerCoordinator,
        description: BinarySensorEntityDescription,
        baby_id: str,
        status: Callable[[str], Mapping[str, Any] | None],
    ) -> None:
        """Set up the sensor; ``status`` reads the baby's source."""
        super().__init__(coordinator, description, baby_id)
        self._status = status

    @property
    @override
    def is_on(self) -> bool:
        """Return whether the source counts the baby as asleep."""
        status = self._status(self._baby_id)
        return bool(status and status["active"])

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the source entity and the sleep it's following."""
        status = self._status(self._baby_id) or {}
        return {key: value for key, value in status.items() if key != "active"}


def baby_binary_sensors(
    coordinator: BabyTrackerCoordinator,
    baby_id: str,
    status: Callable[[str], Mapping[str, Any] | None],
    has_source: Callable[[str], bool],
) -> list[BinarySensorEntity]:
    """Return the fork's binary sensors for one baby."""
    entities: list[BinarySensorEntity] = [
        BabyTrackerAlert(coordinator, description, baby_id) for description in ALERTS
    ]
    entities.append(BabyTrackerNightModeSensor(coordinator, NIGHT_MODE, baby_id))
    entities.append(BabyTrackerNursingSensor(coordinator, NURSING, baby_id))
    if has_source(baby_id):
        entities.append(
            BabyTrackerSleepSourceSensor(coordinator, SLEEP_SOURCE_ACTIVE, baby_id, status)
        )
    return entities
