"""Fork: the per-baby controls Baby Tracker 1.x had, which the buttons read.

Bottle size and Bottle type edit the bottle in the options (Will's Bottle button logs it).
Medicine, Medicine amount and Tummy time minutes are each baby's own, kept in the options too, so
they survive a restart without restoring state.
"""

from __future__ import annotations

from typing import Any, override

from homeassistant.components.number import NumberEntity, NumberEntityDescription, NumberMode
from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.const import EntityCategory, UnitOfTime

from .bottle import BOTTLE_KINDS, MILLILITERS, configured_bottle
from .const import CONF_BOTTLE_SIZE, CONF_BOTTLE_TYPE, CONF_BOTTLE_UNIT
from .coordinator import BabyTrackerCoordinator
from .entity import BabyTrackerBabyEntity
from .extras import MedicineOption
from .fork_options import control, with_control

DEFAULT_MEDICINE_AMOUNT = 1.0
DEFAULT_TUMMY_TIME_MINUTES = 15
MEDICINE = "medicine"
MEDICINE_AMOUNT = "medicine_amount"
TUMMY_TIME_MINUTES = "tummy_time_minutes"


def medicines(coordinator: BabyTrackerCoordinator) -> tuple[MedicineOption, ...]:
    """Return the account's medicines."""
    return coordinator.data.account.medicines


def selected_medicine(coordinator: BabyTrackerCoordinator, baby_id: str) -> MedicineOption | None:
    """Return the baby's chosen medicine (the first on the list until one is chosen)."""
    options = medicines(coordinator)
    chosen = control(coordinator.config_entry.options, baby_id, MEDICINE)
    for medicine in options:
        if medicine.name == chosen:
            return medicine
    return options[0] if options else None


def medicine_amount(coordinator: BabyTrackerCoordinator, baby_id: str) -> float:
    """Return how much the Give medicine button logs: the set amount, else the usual dose."""
    saved = control(coordinator.config_entry.options, baby_id, MEDICINE_AMOUNT)
    if isinstance(saved, int | float) and not isinstance(saved, bool) and saved > 0:
        return float(saved)
    medicine = selected_medicine(coordinator, baby_id)
    if medicine is not None and medicine.dose is not None:
        return medicine.dose
    return DEFAULT_MEDICINE_AMOUNT


def tummy_time_minutes(coordinator: BabyTrackerCoordinator, baby_id: str) -> int:
    """Return how long the Log tummy time button logs."""
    saved = control(coordinator.config_entry.options, baby_id, TUMMY_TIME_MINUTES)
    if isinstance(saved, int | float) and not isinstance(saved, bool) and 1 <= saved <= 120:  # noqa: PLR2004
        return int(saved)
    return DEFAULT_TUMMY_TIME_MINUTES


class _Control(BabyTrackerBabyEntity):
    """A control that saves to the entry's options."""

    _attr_entity_category = EntityCategory.CONFIG

    def _save(self, options: dict[str, Any]) -> None:
        self.hass.config_entries.async_update_entry(self.coordinator.config_entry, options=options)
        # The other controls and the buttons read the options, so every entity refreshes.
        self.coordinator.async_update_listeners()

    def _set_control(self, key: str, value: Any) -> None:
        options = self.coordinator.config_entry.options
        self._save(with_control(options, self._baby_id, key, value))


BOTTLE_SIZE = NumberEntityDescription(key="bottle_size", translation_key="bottle_size")
MEDICINE_AMOUNT_NUMBER = NumberEntityDescription(
    key=MEDICINE_AMOUNT, translation_key=MEDICINE_AMOUNT
)
TUMMY_TIME_NUMBER = NumberEntityDescription(
    key=TUMMY_TIME_MINUTES,
    translation_key=TUMMY_TIME_MINUTES,
    native_min_value=1,
    native_max_value=120,
    native_step=1,
    native_unit_of_measurement=UnitOfTime.MINUTES,
)


class BottleSizeNumber(_Control, NumberEntity):
    """How much the Bottle button logs, in the options' bottle unit."""

    _attr_mode = NumberMode.BOX

    @property
    @override
    def native_unit_of_measurement(self) -> str:
        """Return the bottle's unit."""
        return configured_bottle(self.hass, self.coordinator.config_entry.options)[1]

    @property
    @override
    def native_min_value(self) -> float:
        """Return the smallest bottle."""
        return 10 if self.native_unit_of_measurement == MILLILITERS else 0.5

    @property
    @override
    def native_max_value(self) -> float:
        """Return the largest bottle (as the options form allows)."""
        return 1000 if self.native_unit_of_measurement == MILLILITERS else 32

    @property
    @override
    def native_step(self) -> float:
        """Return the step."""
        return 10 if self.native_unit_of_measurement == MILLILITERS else 0.5

    @property
    @override
    def native_value(self) -> float:
        """Return the bottle size."""
        return configured_bottle(self.hass, self.coordinator.config_entry.options)[0]

    @override
    async def async_set_native_value(self, value: float) -> None:
        """Save the size, keeping the bottle's unit and type."""
        options = self.coordinator.config_entry.options
        _, unit, kind = configured_bottle(self.hass, options)
        self._save(
            {**options, CONF_BOTTLE_SIZE: value, CONF_BOTTLE_UNIT: unit, CONF_BOTTLE_TYPE: kind}
        )


class MedicineAmountNumber(_Control, NumberEntity):
    """How much the Give medicine button logs, in the medicine's own unit."""

    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 0.1
    _attr_native_max_value = 100
    _attr_native_step = 0.1

    @property
    @override
    def native_value(self) -> float:
        """Return the amount."""
        return round(medicine_amount(self.coordinator, self._baby_id), 3)

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the unit of the chosen medicine's doses (ml, tablet), when it has one."""
        medicine = selected_medicine(self.coordinator, self._baby_id)
        return {"unit": medicine.unit} if medicine is not None and medicine.unit else {}

    @override
    async def async_set_native_value(self, value: float) -> None:
        """Save the amount."""
        self._set_control(MEDICINE_AMOUNT, value)


class TummyTimeNumber(_Control, NumberEntity):
    """How long the Log tummy time button logs."""

    _attr_mode = NumberMode.BOX

    @property
    @override
    def native_value(self) -> int:
        """Return the minutes."""
        return tummy_time_minutes(self.coordinator, self._baby_id)

    @override
    async def async_set_native_value(self, value: float) -> None:
        """Save the minutes."""
        self._set_control(TUMMY_TIME_MINUTES, int(value))


BOTTLE_TYPE = SelectEntityDescription(
    key="bottle_type", translation_key="bottle_type", options=list(BOTTLE_KINDS)
)
MEDICINE_SELECT = SelectEntityDescription(key=MEDICINE, translation_key=MEDICINE)


class BottleTypeSelect(_Control, SelectEntity):
    """Whether the Bottle button logs formula or pumped milk."""

    @property
    @override
    def current_option(self) -> str:
        """Return the bottle's type."""
        return configured_bottle(self.hass, self.coordinator.config_entry.options)[2]

    @override
    async def async_select_option(self, option: str) -> None:
        """Save the type, keeping the bottle's size and unit."""
        options = self.coordinator.config_entry.options
        size, unit, _ = configured_bottle(self.hass, options)
        self._save(
            {**options, CONF_BOTTLE_SIZE: size, CONF_BOTTLE_UNIT: unit, CONF_BOTTLE_TYPE: option}
        )


class MedicineSelect(_Control, SelectEntity):
    """Which of the account's medicines the Give medicine button logs."""

    @property
    @override
    def options(self) -> list[str]:
        """Return the account's medicines."""
        return [medicine.name for medicine in medicines(self.coordinator)]

    @property
    @override
    def current_option(self) -> str | None:
        """Return the chosen medicine."""
        medicine = selected_medicine(self.coordinator, self._baby_id)
        return medicine.name if medicine is not None else None

    @override
    async def async_select_option(self, option: str) -> None:
        """Choose the medicine; the amount goes back to its usual dose."""
        options = with_control(
            self.coordinator.config_entry.options, self._baby_id, MEDICINE, option
        )
        self._save(with_control(options, self._baby_id, MEDICINE_AMOUNT, None))


NUMBERS: tuple[
    tuple[NumberEntityDescription, type[BottleSizeNumber | MedicineAmountNumber | TummyTimeNumber]],
    ...,
] = (
    (BOTTLE_SIZE, BottleSizeNumber),
    (MEDICINE_AMOUNT_NUMBER, MedicineAmountNumber),
    (TUMMY_TIME_NUMBER, TummyTimeNumber),
)
SELECTS: tuple[tuple[SelectEntityDescription, type[BottleTypeSelect | MedicineSelect]], ...] = (
    (BOTTLE_TYPE, BottleTypeSelect),
    (MEDICINE_SELECT, MedicineSelect),
)
