"""Fork: the settings Baby Tracker 1.x had beyond Will's bottle.

Alert thresholds, night hours, sleep sources, tracked activities, and the per-baby controls the
buttons read.

They live in the config entry's options, next to Will's bottle settings, under the same keys 1.x
used, so a migrated 1.x entry keeps them.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

# Alert thresholds and night hours (the options form).
CONF_FEEDING_OVERDUE_HOURS = "feeding_overdue_hours"  # 0 = by the baby's age
CONF_LOW_WET_MINIMUM = "low_wet_minimum"
CONF_NIGHT_START_HOUR = "night_start_hour"
CONF_NIGHT_END_HOUR = "night_end_hour"
CONF_FEVER_THRESHOLD = "fever_threshold"  # in Home Assistant's temperature unit

DEFAULT_FEEDING_OVERDUE_HOURS = 0.0
DEFAULT_LOW_WET_MINIMUM = 4
DEFAULT_NIGHT_START_HOUR = 19
DEFAULT_NIGHT_END_HOUR = 7
FEVER_THRESHOLD_F = 100.4
FEVER_THRESHOLD_C = 38.0
# The fever thresholds the form accepts, by unit.
FEVER_THRESHOLD_RANGE = {"°F": (95.0, 108.0), "°C": (35.0, 42.0)}

# Asking for the per-baby settings from the options form.
CONF_CONFIGURE_BABIES = "configure_babies"

# A baby's sleep taken from another entity (a Snoo, an Owlet, a bed sensor).
CONF_SLEEP_SOURCES = "sleep_sources"
CONF_SLEEP_SOURCE_ENTITY = "sleep_source_entity"
CONF_SLEEP_SOURCE_ASLEEP_STATES = "sleep_source_asleep_states"
CONF_SLEEP_GAP_MINUTES = "sleep_gap_minutes"  # a wake shorter than this doesn't end the sleep
CONF_SLEEP_MIN_MINUTES = "sleep_min_minutes"  # a sleep shorter than this is never logged
DEFAULT_SLEEP_ASLEEP_STATES = ["on", "asleep", "sleeping"]
DEFAULT_SLEEP_GAP_MINUTES = 10
DEFAULT_SLEEP_MIN_MINUTES = 5

# Which activities each baby is logged for: {baby_id: [groups]}, or absent for automatic.
CONF_TRACKING = "tracking"
CONF_TRACKED_ACTIVITIES = "tracked_activities"  # the form's field
TRACKING_AUTO = "auto"
TRACKING_GROUPS = ("feeds", "diapers", "sleep", "pumping", "medicine", "growth", "temperature")

# The per-baby values the Medicine, Medicine amount and Tummy time minutes controls hold:
# {baby_id: {control: value}}.
CONF_CONTROLS = "controls"

# The fork's keys: what an options save keeps when the form didn't show them.
FORK_KEYS = (
    CONF_FEEDING_OVERDUE_HOURS,
    CONF_LOW_WET_MINIMUM,
    CONF_NIGHT_START_HOUR,
    CONF_NIGHT_END_HOUR,
    CONF_FEVER_THRESHOLD,
    CONF_SLEEP_SOURCES,
    CONF_TRACKING,
    CONF_CONTROLS,
)


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def number_option(options: Mapping[str, Any], key: str, default: float) -> float:
    """Return a numeric option, or its default when it's missing or not a number."""
    value = _number(options.get(key))
    return default if value is None else value


def hour_option(options: Mapping[str, Any], key: str, default: int) -> int:
    """Return an hour of the day (0-23) from the options, or its default."""
    value = _number(options.get(key))
    if value is None or not 0 <= value <= 23:  # noqa: PLR2004
        return default
    return int(value)


def fever_threshold(options: Mapping[str, Any], unit: str) -> float:
    """Return the fever threshold in ``unit`` (°F or °C): the saved one, else 100.4 °F / 38 °C."""
    default = FEVER_THRESHOLD_C if unit == "°C" else FEVER_THRESHOLD_F
    return number_option(options, CONF_FEVER_THRESHOLD, default)


@dataclass(frozen=True, slots=True)
class SleepSourceSettings:
    """How one baby's sleep is read from another entity."""

    entity_id: str
    asleep_states: tuple[str, ...]
    gap_minutes: int
    min_minutes: int


def sleep_sources(options: Mapping[str, Any]) -> dict[str, SleepSourceSettings]:
    """Return the valid sleep sources in the options, by baby ID, with defaults filled in."""
    found: dict[str, SleepSourceSettings] = {}
    saved = options.get(CONF_SLEEP_SOURCES)
    if not isinstance(saved, Mapping):
        return found
    for baby_id, settings in saved.items():
        if not isinstance(settings, Mapping):
            continue
        entity_id = settings.get(CONF_SLEEP_SOURCE_ENTITY)
        if not isinstance(entity_id, str) or not entity_id:
            continue
        states = settings.get(CONF_SLEEP_SOURCE_ASLEEP_STATES) or DEFAULT_SLEEP_ASLEEP_STATES
        gap = _number(settings.get(CONF_SLEEP_GAP_MINUTES))
        minimum = _number(settings.get(CONF_SLEEP_MIN_MINUTES))
        found[str(baby_id)] = SleepSourceSettings(
            entity_id,
            tuple(str(state).lower() for state in states),
            int(gap) if gap is not None else DEFAULT_SLEEP_GAP_MINUTES,
            int(minimum) if minimum is not None else DEFAULT_SLEEP_MIN_MINUTES,
        )
    return found


def manual_tracking(options: Mapping[str, Any], baby_id: str) -> frozenset[str] | None:
    """Return the groups set by hand for a baby, or None when it's automatic."""
    saved = options.get(CONF_TRACKING)
    setting = saved.get(baby_id) if isinstance(saved, Mapping) else None
    if isinstance(setting, list | tuple):
        return frozenset(group for group in setting if group in TRACKING_GROUPS)
    return None


def control(options: Mapping[str, Any], baby_id: str, key: str) -> Any:
    """Return one of a baby's control values, or None when it was never set."""
    saved = options.get(CONF_CONTROLS)
    baby = saved.get(baby_id) if isinstance(saved, Mapping) else None
    return baby.get(key) if isinstance(baby, Mapping) else None


def with_control(options: Mapping[str, Any], baby_id: str, key: str, value: Any) -> dict[str, Any]:
    """Return the options with one of a baby's control values set."""
    saved = options.get(CONF_CONTROLS)
    controls = {k: dict(v) for k, v in saved.items()} if isinstance(saved, Mapping) else {}
    controls.setdefault(baby_id, {})[key] = value
    return {**options, CONF_CONTROLS: controls}
