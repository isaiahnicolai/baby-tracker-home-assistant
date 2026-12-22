"""Fork: the options Baby Tracker 1.x had, added to Will's options form.

The form gains the alert thresholds and night hours, and a box that goes on to one step per baby:
its sleep source (an Owlet, a Snoo) and which activities it's tracked for.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

import probatio
from homeassistant.config_entries import ConfigFlowResult, OptionsFlow
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .fork_options import (
    CONF_CONFIGURE_BABIES,
    CONF_FEEDING_OVERDUE_HOURS,
    CONF_FEVER_THRESHOLD,
    CONF_LOW_WET_MINIMUM,
    CONF_NIGHT_END_HOUR,
    CONF_NIGHT_START_HOUR,
    CONF_SLEEP_GAP_MINUTES,
    CONF_SLEEP_MIN_MINUTES,
    CONF_SLEEP_SOURCE_ASLEEP_STATES,
    CONF_SLEEP_SOURCE_ENTITY,
    CONF_SLEEP_SOURCES,
    CONF_TRACKED_ACTIVITIES,
    CONF_TRACKING,
    DEFAULT_FEEDING_OVERDUE_HOURS,
    DEFAULT_LOW_WET_MINIMUM,
    DEFAULT_NIGHT_END_HOUR,
    DEFAULT_NIGHT_START_HOUR,
    DEFAULT_SLEEP_ASLEEP_STATES,
    DEFAULT_SLEEP_GAP_MINUTES,
    DEFAULT_SLEEP_MIN_MINUTES,
    FEVER_THRESHOLD_RANGE,
    FORK_KEYS,
    TRACKING_AUTO,
    TRACKING_GROUPS,
    sleep_sources,
)

ALERT_KEYS = (
    CONF_FEEDING_OVERDUE_HOURS,
    CONF_LOW_WET_MINIMUM,
    CONF_NIGHT_START_HOUR,
    CONF_NIGHT_END_HOUR,
    CONF_FEVER_THRESHOLD,
)


def _box(low: float, high: float, step: float | Literal["any"] = 1) -> NumberSelector:
    return NumberSelector(
        NumberSelectorConfig(min=low, max=high, step=step, mode=NumberSelectorMode.BOX)
    )


def _suggested(value: Any) -> dict[str, Any] | None:
    return {"suggested_value": value} if value is not None else None


def alert_fields(shown: Mapping[str, Any]) -> dict[Any, Any]:
    """Return the form's alert fields, showing ``shown`` (what's saved, or was just typed)."""
    return {
        probatio.Optional(
            CONF_FEEDING_OVERDUE_HOURS,
            description=_suggested(
                shown.get(CONF_FEEDING_OVERDUE_HOURS, DEFAULT_FEEDING_OVERDUE_HOURS)
            ),
        ): _box(0, 24, 0.5),
        probatio.Optional(
            CONF_LOW_WET_MINIMUM,
            description=_suggested(shown.get(CONF_LOW_WET_MINIMUM, DEFAULT_LOW_WET_MINIMUM)),
        ): _box(1, 20),
        probatio.Optional(
            CONF_NIGHT_START_HOUR,
            description=_suggested(shown.get(CONF_NIGHT_START_HOUR, DEFAULT_NIGHT_START_HOUR)),
        ): _box(0, 23),
        probatio.Optional(
            CONF_NIGHT_END_HOUR,
            description=_suggested(shown.get(CONF_NIGHT_END_HOUR, DEFAULT_NIGHT_END_HOUR)),
        ): _box(0, 23),
        probatio.Optional(
            CONF_FEVER_THRESHOLD, description=_suggested(shown.get(CONF_FEVER_THRESHOLD))
        ): _box(35, 108, "any"),
        probatio.Optional(CONF_CONFIGURE_BABIES, default=False): BooleanSelector(),
    }


def alert_errors(user_input: Mapping[str, Any], temperature_unit: str) -> dict[str, str]:
    """Return the form's errors in the alert fields."""
    fever = user_input.get(CONF_FEVER_THRESHOLD)
    low, high = FEVER_THRESHOLD_RANGE.get(temperature_unit, FEVER_THRESHOLD_RANGE["°F"])
    if fever is not None and not low <= fever <= high:
        return {CONF_FEVER_THRESHOLD: "invalid_fever_threshold"}
    return {}


def alert_values(user_input: Mapping[str, Any]) -> dict[str, Any]:
    """Return the alert settings typed in the form (whole numbers where they're counts)."""
    values: dict[str, Any] = {}
    for key in ALERT_KEYS:
        if (value := user_input.get(key)) is None:
            continue
        values[key] = (
            int(value)
            if key != CONF_FEVER_THRESHOLD and key != CONF_FEEDING_OVERDUE_HOURS
            else float(value)
        )
    return values


def kept_fork_options(options: Mapping[str, Any], *, without: tuple[str, ...]) -> dict[str, Any]:
    """Return the fork's saved options, less ``without``, for a save that doesn't change them."""
    return {key: options[key] for key in FORK_KEYS if key in options and key not in without}


class BabySettingsSteps(OptionsFlow):
    """One step per baby, after the options form: its sleep source and tracked activities."""

    _saved: dict[str, Any]
    _sleep_sources: dict[str, Any]
    _tracking: dict[str, Any]
    _babies_left: list[tuple[str, str]]

    async def async_start_baby_steps(self, saved: dict[str, Any]) -> ConfigFlowResult:
        """Go on to the per-baby steps, saving ``saved`` with what they collect."""
        options = self.config_entry.options
        self._saved = saved
        sources = options.get(CONF_SLEEP_SOURCES)
        self._sleep_sources = dict(sources) if isinstance(sources, Mapping) else {}
        tracking = options.get(CONF_TRACKING)
        self._tracking = (
            {k: v for k, v in tracking.items() if isinstance(v, list)}
            if isinstance(tracking, Mapping)
            else {}
        )
        coordinator = self.config_entry.runtime_data
        self._babies_left = [
            (baby_id, baby.name or baby_id) for baby_id, baby in coordinator.data.babies.items()
        ]
        return await self._async_next_baby()

    async def _async_next_baby(self) -> ConfigFlowResult:
        if self._babies_left:
            return await self.async_step_baby()
        data = {
            key: value
            for key, value in self._saved.items()
            if key not in (CONF_SLEEP_SOURCES, CONF_TRACKING)
        }
        if self._sleep_sources:
            data[CONF_SLEEP_SOURCES] = self._sleep_sources
        if self._tracking:
            data[CONF_TRACKING] = self._tracking
        if sleep_sources(data) != sleep_sources(self.config_entry.options):
            # The sources are followed from setup, so a change takes a reload, once saved.
            self.hass.config_entries.async_schedule_reload(self.config_entry.entry_id)
        return self.async_create_entry(data=data)

    async def async_step_baby(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for one baby's sleep source and tracked activities."""
        baby_id, name = self._babies_left[0]
        errors: dict[str, str] = {}
        if user_input is not None:
            tracked = user_input.get(CONF_TRACKED_ACTIVITIES) or [TRACKING_AUTO]
            source = {k: v for k, v in user_input.items() if k != CONF_TRACKED_ACTIVITIES}
            if not source.get(CONF_SLEEP_SOURCE_ENTITY):
                self._sleep_sources.pop(baby_id, None)
            elif not source.get(CONF_SLEEP_SOURCE_ASLEEP_STATES):
                errors[CONF_SLEEP_SOURCE_ASLEEP_STATES] = "no_asleep_states"
            else:
                source[CONF_SLEEP_GAP_MINUTES] = int(source.get(CONF_SLEEP_GAP_MINUTES, 0))
                source[CONF_SLEEP_MIN_MINUTES] = int(source.get(CONF_SLEEP_MIN_MINUTES, 0))
                self._sleep_sources[baby_id] = source
            if not errors:
                if TRACKING_AUTO in tracked:
                    self._tracking.pop(baby_id, None)
                else:
                    self._tracking[baby_id] = [g for g in TRACKING_GROUPS if g in tracked]
                self._babies_left.pop(0)
                return await self._async_next_baby()

        saved = user_input if user_input is not None else self._sleep_sources.get(baby_id, {})
        tracked = (
            user_input.get(CONF_TRACKED_ACTIVITIES)
            if user_input is not None
            else self._tracking.get(baby_id)
        )
        schema = probatio.Schema(
            {
                probatio.Optional(
                    CONF_SLEEP_SOURCE_ENTITY,
                    description=_suggested(saved.get(CONF_SLEEP_SOURCE_ENTITY)),
                ): EntitySelector(EntitySelectorConfig()),
                probatio.Optional(
                    CONF_SLEEP_SOURCE_ASLEEP_STATES,
                    default=saved.get(CONF_SLEEP_SOURCE_ASLEEP_STATES, DEFAULT_SLEEP_ASLEEP_STATES),
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=DEFAULT_SLEEP_ASLEEP_STATES, custom_value=True, multiple=True
                    )
                ),
                probatio.Optional(
                    CONF_SLEEP_GAP_MINUTES,
                    default=saved.get(CONF_SLEEP_GAP_MINUTES, DEFAULT_SLEEP_GAP_MINUTES),
                ): _box(0, 180),
                probatio.Optional(
                    CONF_SLEEP_MIN_MINUTES,
                    default=saved.get(CONF_SLEEP_MIN_MINUTES, DEFAULT_SLEEP_MIN_MINUTES),
                ): _box(0, 180),
                probatio.Optional(
                    CONF_TRACKED_ACTIVITIES, default=tracked or [TRACKING_AUTO]
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=[TRACKING_AUTO, *TRACKING_GROUPS],
                        multiple=True,
                        translation_key=CONF_TRACKED_ACTIVITIES,
                        mode=SelectSelectorMode.LIST,
                    )
                ),
            }
        )
        return self.async_show_form(
            step_id="baby",
            data_schema=schema,
            errors=errors,
            description_placeholders={"baby": name},
        )
