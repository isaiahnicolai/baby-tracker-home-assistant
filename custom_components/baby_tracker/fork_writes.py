"""Fork: writes Baby Tracker 1.x had that Will's integration doesn't, built on writes.py."""

from __future__ import annotations

from contextlib import suppress
from datetime import datetime

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.storage import Store
from pybabytracker import (
    AmbiguousSelectionError,
    BabyTrackerClient,
    ObjectIdInUseError,
    SelectionExistsError,
    SyncEngine,
    UnknownSelectionError,
    ValidationError,
)

from .const import DOMAIN, STORAGE_VERSION
from .coordinator import BabyTrackerCoordinator, storage_key
from .writes import (
    VALIDATION_KEYS,
    _add,
    _error,
    _in_home_assistant_time,
    _note,
    async_log_activity,
    validation_error,
)

BATH = "Bath"
TUMMY_TIME = "Tummy Time"


async def async_log_new_activity(
    coordinator: BabyTrackerCoordinator,
    baby_id: str,
    activity: str,
    *,
    minutes: int = 0,
    time: datetime | None = None,
    note: str = "",
    object_id: str | None = None,
) -> None:
    """Add an activity, adding its type to the account's list first if it isn't there.

    A bath is logged this way: the library can't write the app's bath record, and the app shows
    an activity called Bath under its activities.
    """
    name = activity.strip()
    moment, offset = _in_home_assistant_time(time)

    async def add(engine: SyncEngine, client: BabyTrackerClient, object_id: str | None) -> object:
        try:
            try:
                engine.find_activity(name)
            except UnknownSelectionError:
                with suppress(SelectionExistsError):
                    await engine.add_activity_type(client, name)
            return await engine.add_activity(
                client,
                baby_id,
                name,
                duration=minutes,
                time=moment,
                timezone_offset=offset,
                note=_note(note),
                object_id=object_id,
            )
        except ObjectIdInUseError:
            raise
        except AmbiguousSelectionError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="ambiguous_selection",
                translation_placeholders={"medicine": name, "ids": ", ".join(err.object_ids)},
            ) from err
        except ValidationError as err:
            raise validation_error(
                VALIDATION_KEYS.get(type(err), "invalid_selection_name")
            ) from err
        except ValueError as err:
            raise _error("write_failed", error=str(err)) from err

    await _add(coordinator, object_id, add)


async def async_log_bath(
    coordinator: BabyTrackerCoordinator,
    baby_id: str,
    *,
    minutes: int = 0,
    time: datetime | None = None,
    note: str = "",
    object_id: str | None = None,
) -> None:
    """Add a bath, as an activity called Bath."""
    await async_log_new_activity(
        coordinator, baby_id, BATH, minutes=minutes, time=time, note=note, object_id=object_id
    )


async def async_log_tummy_time(
    coordinator: BabyTrackerCoordinator, baby_id: str, minutes: int
) -> None:
    """Add tummy time, one of the app's built-in activities."""
    await async_log_activity(coordinator, baby_id, TUMMY_TIME, minutes=minutes)


async def async_sync_now(coordinator: BabyTrackerCoordinator) -> None:
    """Sync the account now."""
    await coordinator.async_refresh()
    if not coordinator.last_update_success:
        raise _error("write_failed", error="the sync failed; see the logs")


async def async_force_resync(hass: HomeAssistant, coordinator: BabyTrackerCoordinator) -> None:
    """Throw away the saved copy of the account and load it again from the service.

    Home Assistant keeps its device in the account, so records it added stay its own.
    """
    entry = coordinator.config_entry
    async with coordinator.exclusive():
        await Store(hass, STORAGE_VERSION, storage_key(entry.entry_id)).async_remove()
    hass.config_entries.async_schedule_reload(entry.entry_id)
