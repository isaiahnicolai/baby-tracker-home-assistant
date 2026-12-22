"""Fork: the buttons Baby Tracker 1.x had beyond Will's diaper, bottle and discard buttons."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import override

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.exceptions import ServiceValidationError

from .const import DOMAIN
from .controls import medicine_amount, selected_medicine, tummy_time_minutes
from .coordinator import BabyTrackerCoordinator
from .entity import BabyTrackerAccountEntity, BabyTrackerBabyEntity
from .fork_writes import (
    async_force_resync,
    async_log_bath,
    async_log_tummy_time,
    async_sync_now,
)
from .writes import (
    async_log_medicine,
    async_start_nursing,
    async_start_sleep,
    async_stop_nursing,
    async_stop_sleep,
    async_undo,
)

type PressFn = Callable[[BabyTrackerCoordinator, str], Awaitable[None]]


@dataclass(frozen=True, kw_only=True)
class ExtraButtonDescription(ButtonEntityDescription):
    """A fork button for one baby."""

    press_fn: PressFn


async def _start_sleep(coordinator: BabyTrackerCoordinator, baby_id: str) -> None:
    await async_start_sleep(coordinator, baby_id)


async def _end_sleep(coordinator: BabyTrackerCoordinator, baby_id: str) -> None:
    await async_stop_sleep(coordinator, baby_id)


async def _give_medicine(coordinator: BabyTrackerCoordinator, baby_id: str) -> None:
    medicine = selected_medicine(coordinator, baby_id)
    if medicine is None:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_medicine")
    await async_log_medicine(
        coordinator, baby_id, medicine.name, amount=medicine_amount(coordinator, baby_id)
    )


def _nursing(side: str) -> PressFn:
    async def press(coordinator: BabyTrackerCoordinator, baby_id: str) -> None:
        # Pressing the other side's button switches the running timer to it.
        await async_start_nursing(coordinator, baby_id, side)

    return press


async def _end_nursing(coordinator: BabyTrackerCoordinator, baby_id: str) -> None:
    await async_stop_nursing(coordinator, baby_id)


async def _tummy_time(coordinator: BabyTrackerCoordinator, baby_id: str) -> None:
    await async_log_tummy_time(coordinator, baby_id, tummy_time_minutes(coordinator, baby_id))


async def _undo_last(coordinator: BabyTrackerCoordinator, baby_id: str) -> None:
    await async_undo(coordinator, baby_id=baby_id)


async def _bath(coordinator: BabyTrackerCoordinator, baby_id: str) -> None:
    await async_log_bath(coordinator, baby_id)


EXTRA_BABY_BUTTONS: tuple[ExtraButtonDescription, ...] = (
    ExtraButtonDescription(key="start_sleep", translation_key="start_sleep", press_fn=_start_sleep),
    ExtraButtonDescription(key="end_sleep", translation_key="end_sleep", press_fn=_end_sleep),
    ExtraButtonDescription(
        key="give_medicine", translation_key="give_medicine", press_fn=_give_medicine
    ),
    ExtraButtonDescription(
        key="start_nursing_left", translation_key="start_nursing_left", press_fn=_nursing("left")
    ),
    ExtraButtonDescription(
        key="start_nursing_right",
        translation_key="start_nursing_right",
        press_fn=_nursing("right"),
    ),
    ExtraButtonDescription(key="end_nursing", translation_key="end_nursing", press_fn=_end_nursing),
    ExtraButtonDescription(
        key="log_tummy_time", translation_key="log_tummy_time", press_fn=_tummy_time
    ),
    ExtraButtonDescription(key="undo_last", translation_key="undo_last", press_fn=_undo_last),
    ExtraButtonDescription(key="log_bath", translation_key="log_bath", press_fn=_bath),
)


class BabyTrackerExtraButton(BabyTrackerBabyEntity, ButtonEntity):
    """One of the fork's buttons for a baby."""

    entity_description: ExtraButtonDescription

    @override
    async def async_press(self) -> None:
        """Run the button's action for its baby."""
        await self.entity_description.press_fn(self.coordinator, self._baby_id)


SYNC_NOW = ButtonEntityDescription(
    key="sync_now", translation_key="sync_now", entity_category=EntityCategory.CONFIG
)
FORCE_RESYNC = ButtonEntityDescription(
    key="force_resync", translation_key="force_resync", entity_category=EntityCategory.CONFIG
)


class BabyTrackerSyncButton(BabyTrackerAccountEntity, ButtonEntity):
    """Sync the account now."""

    @override
    async def async_press(self) -> None:
        """Sync."""
        await async_sync_now(self.coordinator)


class BabyTrackerForceResyncButton(BabyTrackerAccountEntity, ButtonEntity):
    """Load the account again from the service, from scratch."""

    @override
    async def async_press(self) -> None:
        """Throw away the saved copy and reload."""
        await async_force_resync(self.hass, self.coordinator)
