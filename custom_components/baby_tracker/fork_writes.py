"""Fork: writes Baby Tracker 1.x had that Will's integration doesn't, built on writes.py."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextlib import suppress
from datetime import datetime, timedelta

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.storage import Store
from pybabytracker import (
    AmbiguousSelectionError,
    BabyTrackerClient,
    Measurement,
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
    _write,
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


def _refused(key: str, err: Exception) -> ServiceValidationError:
    """Return a refusal of bad input, with the library's reason."""
    return ServiceValidationError(
        translation_domain=DOMAIN, translation_key=key, translation_placeholders={"error": str(err)}
    )


async def async_log_growth(
    coordinator: BabyTrackerCoordinator,
    baby_id: str,
    *,
    weight: float | None = None,
    weight_unit: str = "lb",
    length: float | None = None,
    head: float | None = None,
    length_unit: str = "in",
    time: datetime | None = None,
    note: str = "",
    object_id: str | None = None,
) -> None:
    """Add a growth measurement: any of weight, length, and head circumference.

    A weight in pounds is decimal pounds (9 lb 4 oz is 9.25). Length and head share a unit.
    """
    if weight is None and length is None and head is None:
        raise validation_error("no_growth")
    moment, offset = _in_home_assistant_time(time)

    def measure(value: float | None, unit: str) -> Measurement | None:
        return None if value is None else Measurement(value, unit)

    async def add(engine: SyncEngine, client: BabyTrackerClient, object_id: str | None) -> object:
        try:
            return await engine.add_growth(
                client,
                baby_id,
                weight=measure(weight, weight_unit),
                length=measure(length, length_unit),
                head=measure(head, length_unit),
                time=moment,
                timezone_offset=offset,
                note=_note(note),
                object_id=object_id,
            )
        except ObjectIdInUseError:
            raise
        except ValueError as err:
            raise _refused("invalid_growth", err) from err

    await _add(coordinator, object_id, add)


type _TypeAdder = Callable[[SyncEngine, BabyTrackerClient, str], Awaitable[object]]
type _Finder = Callable[[SyncEngine, str], object]


async def _log_picked(
    coordinator: BabyTrackerCoordinator,
    object_id: str | None,
    name: str,
    find: _Finder,
    add_type: _TypeAdder,
    add_record: Callable[[SyncEngine, BabyTrackerClient, str | None], Awaitable[object]],
) -> None:
    """Add a record that names a pick-list entry, adding the entry first if it's new."""
    name = name.strip()

    async def add(engine: SyncEngine, client: BabyTrackerClient, object_id: str | None) -> object:
        try:
            try:
                find(engine, name)
            except UnknownSelectionError:
                with suppress(SelectionExistsError):
                    await add_type(engine, client, name)
            return await add_record(engine, client, object_id)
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
            raise _refused("invalid_entry", err) from err

    await _add(coordinator, object_id, add)


async def async_log_milestone(
    coordinator: BabyTrackerCoordinator,
    baby_id: str,
    milestone: str,
    *,
    time: datetime | None = None,
    note: str = "",
    object_id: str | None = None,
) -> None:
    """Mark a milestone reached, adding it to the baby's list if it's new."""
    moment, offset = _in_home_assistant_time(time)

    async def add_type(engine: SyncEngine, client: BabyTrackerClient, name: str) -> object:
        return await engine.add_milestone_type(client, name)

    async def add(engine: SyncEngine, client: BabyTrackerClient, object_id: str | None) -> object:
        return await engine.add_milestone(
            client,
            baby_id,
            milestone.strip(),
            time=moment,
            timezone_offset=offset,
            note=_note(note),
            object_id=object_id,
        )

    await _log_picked(
        coordinator,
        object_id,
        milestone,
        lambda engine, name: engine.find_milestone(name, baby_id),
        add_type,
        add,
    )


async def async_log_vaccine(
    coordinator: BabyTrackerCoordinator,
    baby_id: str,
    vaccine: str,
    *,
    time: datetime | None = None,
    note: str = "",
    object_id: str | None = None,
) -> None:
    """Log a vaccine given, adding it to the account's list if it's new."""
    moment, offset = _in_home_assistant_time(time)

    async def add_type(engine: SyncEngine, client: BabyTrackerClient, name: str) -> object:
        return await engine.add_vaccine_type(client, name)

    async def add(engine: SyncEngine, client: BabyTrackerClient, object_id: str | None) -> object:
        return await engine.add_vaccine(
            client,
            baby_id,
            vaccine.strip(),
            time=moment,
            timezone_offset=offset,
            note=_note(note),
            object_id=object_id,
        )

    await _log_picked(
        coordinator,
        object_id,
        vaccine,
        lambda engine, name: engine.find_vaccine(name),
        add_type,
        add,
    )


async def async_log_joy(
    coordinator: BabyTrackerCoordinator,
    baby_id: str,
    note: str,
    *,
    time: datetime | None = None,
    object_id: str | None = None,
) -> None:
    """Add a joy: a moment worth keeping, told in its note."""
    if not note.strip():
        raise validation_error("empty_joy")
    moment, offset = _in_home_assistant_time(time)

    async def add(engine: SyncEngine, client: BabyTrackerClient, object_id: str | None) -> object:
        try:
            return await engine.add_joy(
                client,
                baby_id,
                time=moment,
                timezone_offset=offset,
                note=note,
                object_id=object_id,
            )
        except ObjectIdInUseError:
            raise
        except ValueError as err:
            raise _refused("invalid_entry", err) from err

    await _add(coordinator, object_id, add)


async def async_add_medicine(
    coordinator: BabyTrackerCoordinator,
    name: str,
    *,
    unit: str,
    dose: float,
    interval_hours: int,
    prescription: bool = False,
) -> None:
    """Add a medicine to the account's list, for log_medicine and the medicine select."""

    async def add(engine: SyncEngine, client: BabyTrackerClient) -> object:
        try:
            return await engine.add_medicine(
                client,
                name,
                unit=unit,
                amount_per_time=dose,
                interval=timedelta(hours=interval_hours),
                prescription=prescription,
            )
        except SelectionExistsError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="already_listed",
                translation_placeholders={"name": name.strip()},
            ) from err
        except ValueError as err:
            raise _refused("invalid_entry", err) from err

    await _write(coordinator, add)


async def async_add_food(coordinator: BabyTrackerCoordinator, name: str) -> None:
    """Add a food to the account's list, for log_solids."""

    async def add(engine: SyncEngine, client: BabyTrackerClient) -> object:
        try:
            return await engine.add_food(client, name)
        except SelectionExistsError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="already_listed",
                translation_placeholders={"name": name.strip()},
            ) from err
        except ValueError as err:
            raise _refused("invalid_entry", err) from err

    await _write(coordinator, add)


async def async_delete_record(coordinator: BabyTrackerCoordinator, object_id: str) -> None:
    """Delete any record by its ID, whichever device made it, as the apps can."""

    async def delete(engine: SyncEngine, client: BabyTrackerClient) -> None:
        await engine.delete_record(client, object_id.upper(), any_device=True)

    await _write(coordinator, delete)
