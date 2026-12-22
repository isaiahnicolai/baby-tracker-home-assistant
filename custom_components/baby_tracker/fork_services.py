"""Fork: the actions Baby Tracker 1.x had that Will's integration doesn't, in his log_* style.

They name a baby with ``device_id`` and an account with ``config_entry_id``, as his do. The
writes are in fork_writes.py.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

import probatio
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.util.json import JsonValueType

from .alerts import DATA_ALERTS
from .const import DOMAIN
from .coordinator import BabyTrackerCoordinator
from .fork_writes import (
    async_add_food,
    async_add_medicine,
    async_delete_record,
    async_force_resync,
    async_log_bath,
    async_log_growth,
    async_log_joy,
    async_log_milestone,
    async_log_vaccine,
    async_sync_now,
)
from .services import BabyTrackerServiceArgument as Arg
from .services import _baby, _baby_schema, _entry_coordinator, _uuid_upper, _whole_minutes
from .writes import validation_error


class ForkService(StrEnum):
    """The names of the fork's actions."""

    LOG_BATH = "log_bath"
    LOG_GROWTH = "log_growth"
    LOG_MILESTONE = "log_milestone"
    LOG_VACCINE = "log_vaccine"
    LOG_JOY = "log_joy"
    ADD_MEDICINE = "add_medicine"
    ADD_FOOD = "add_food"
    DELETE_RECORD = "delete_record"
    LIST_BABIES = "list_babies"
    SYNC = "sync"
    FORCE_RESYNC = "force_resync"
    DISMISS_ALERT = "dismiss_alert"
    DISMISS_ALL_ALERTS = "dismiss_all_alerts"


WEIGHT = "weight"
WEIGHT_UNIT = "weight_unit"
LENGTH = "length"
HEAD = "head"
LENGTH_UNIT = "length_unit"
MILESTONE = "milestone"
VACCINE = "vaccine"
NAME = "name"
DOSE = "dose"
INTERVAL_HOURS = "interval_hours"
PRESCRIPTION = "prescription"

_RECORD = {
    probatio.Optional(Arg.TIME): cv.datetime,
    probatio.Optional(Arg.NOTE, default=""): cv.string,
    probatio.Optional(Arg.OBJECT_ID): _uuid_upper,
}
_POSITIVE = probatio.All(probatio.Coerce(float), probatio.Range(min=0, min_included=False))
_ACCOUNT = {probatio.Required(Arg.CONFIG_ENTRY_ID): cv.string}

LOG_BATH_SCHEMA = _baby_schema(
    {
        probatio.Optional(Arg.MINUTES, default=0): probatio.All(
            _whole_minutes, probatio.Range(0, 1440)
        ),
        **_RECORD,
    }
)
LOG_GROWTH_SCHEMA = _baby_schema(
    {
        probatio.Optional(WEIGHT): _POSITIVE,
        probatio.Optional(WEIGHT_UNIT, default="lb"): probatio.In(["lb", "kg"]),
        probatio.Optional(LENGTH): _POSITIVE,
        probatio.Optional(HEAD): _POSITIVE,
        probatio.Optional(LENGTH_UNIT, default="in"): probatio.In(["in", "cm"]),
        **_RECORD,
    }
)
LOG_MILESTONE_SCHEMA = _baby_schema({probatio.Required(MILESTONE): cv.string, **_RECORD})
LOG_VACCINE_SCHEMA = _baby_schema({probatio.Required(VACCINE): cv.string, **_RECORD})
LOG_JOY_SCHEMA = _baby_schema(
    {
        probatio.Required(Arg.NOTE): cv.string,
        probatio.Optional(Arg.TIME): cv.datetime,
        probatio.Optional(Arg.OBJECT_ID): _uuid_upper,
    }
)
ADD_MEDICINE_SCHEMA = probatio.Schema(
    {
        **_ACCOUNT,
        probatio.Required(NAME): cv.string,
        probatio.Required(Arg.UNIT): cv.string,
        probatio.Required(DOSE): _POSITIVE,
        probatio.Required(INTERVAL_HOURS): probatio.All(int, probatio.Range(1, 72)),
        probatio.Optional(PRESCRIPTION, default=False): cv.boolean,
    }
)
ADD_FOOD_SCHEMA = probatio.Schema({**_ACCOUNT, probatio.Required(NAME): cv.string})
DELETE_RECORD_SCHEMA = probatio.Schema({**_ACCOUNT, probatio.Required(Arg.OBJECT_ID): _uuid_upper})
ACCOUNT_SCHEMA = probatio.Schema(_ACCOUNT)
LIST_BABIES_SCHEMA = probatio.Schema({probatio.Optional(Arg.CONFIG_ENTRY_ID): cv.string})
DISMISS_ALERT_SCHEMA = probatio.Schema({probatio.Required(ATTR_ENTITY_ID): cv.entity_ids})
DISMISS_ALL_ALERTS_SCHEMA = probatio.Schema({probatio.Optional(Arg.DEVICE_ID): cv.string})


def _record(call: ServiceCall) -> dict[str, Any]:
    return {
        "time": call.data.get(Arg.TIME),
        "note": call.data[Arg.NOTE],
        "object_id": call.data.get(Arg.OBJECT_ID),
    }


def _account(call: ServiceCall) -> BabyTrackerCoordinator:
    return _entry_coordinator(call.hass, call.data[Arg.CONFIG_ENTRY_ID])


async def _log_bath(call: ServiceCall) -> None:
    coordinator, baby_id = _baby(call)
    await async_log_bath(coordinator, baby_id, minutes=call.data[Arg.MINUTES], **_record(call))


async def _log_growth(call: ServiceCall) -> None:
    coordinator, baby_id = _baby(call)
    await async_log_growth(
        coordinator,
        baby_id,
        weight=call.data.get(WEIGHT),
        weight_unit=call.data[WEIGHT_UNIT],
        length=call.data.get(LENGTH),
        head=call.data.get(HEAD),
        length_unit=call.data[LENGTH_UNIT],
        **_record(call),
    )


async def _log_milestone(call: ServiceCall) -> None:
    coordinator, baby_id = _baby(call)
    await async_log_milestone(coordinator, baby_id, call.data[MILESTONE], **_record(call))


async def _log_vaccine(call: ServiceCall) -> None:
    coordinator, baby_id = _baby(call)
    await async_log_vaccine(coordinator, baby_id, call.data[VACCINE], **_record(call))


async def _log_joy(call: ServiceCall) -> None:
    coordinator, baby_id = _baby(call)
    await async_log_joy(
        coordinator,
        baby_id,
        call.data[Arg.NOTE],
        time=call.data.get(Arg.TIME),
        object_id=call.data.get(Arg.OBJECT_ID),
    )


async def _add_medicine(call: ServiceCall) -> None:
    await async_add_medicine(
        _account(call),
        call.data[NAME],
        unit=call.data[Arg.UNIT],
        dose=call.data[DOSE],
        interval_hours=call.data[INTERVAL_HOURS],
        prescription=call.data[PRESCRIPTION],
    )


async def _add_food(call: ServiceCall) -> None:
    await async_add_food(_account(call), call.data[NAME])


async def _delete_record(call: ServiceCall) -> None:
    await async_delete_record(_account(call), call.data[Arg.OBJECT_ID])


async def _sync(call: ServiceCall) -> None:
    await async_sync_now(_account(call))


async def _force_resync(call: ServiceCall) -> None:
    await async_force_resync(call.hass, _account(call))


async def _list_babies(call: ServiceCall) -> ServiceResponse:
    """Each loaded account's babies, with the device_id the other actions take."""
    hass = call.hass
    if Arg.CONFIG_ENTRY_ID in call.data:
        coordinators = [_account(call)]
    else:
        coordinators = [
            entry.runtime_data for entry in hass.config_entries.async_loaded_entries(DOMAIN)
        ]
    devices = dr.async_get(hass)
    babies: list[JsonValueType] = []
    for coordinator in coordinators:
        for baby_id, baby in coordinator.data.babies.items():
            device = devices.async_get_device(identifiers={(DOMAIN, baby_id)})
            babies.append(
                {
                    "name": baby.name,
                    "baby_id": baby_id,
                    "device_id": device.id if device else None,
                    "config_entry_id": coordinator.config_entry.entry_id,
                }
            )
    return {"babies": babies}


async def _dismiss_alert(call: ServiceCall) -> None:
    alerts = call.hass.data.get(DATA_ALERTS, {})
    for entity_id in call.data[ATTR_ENTITY_ID]:
        alert = alerts.get(entity_id)
        if alert is None:
            raise validation_error("not_an_alert")
        alert.async_dismiss()


async def _dismiss_all_alerts(call: ServiceCall) -> None:
    baby_id: str | None = None
    if Arg.DEVICE_ID in call.data:
        _, baby_id = _baby(call)
    for alert in list(call.hass.data.get(DATA_ALERTS, {}).values()):
        if baby_id is None or alert.baby_id == baby_id:
            alert.async_dismiss()


_ACTIONS: tuple[tuple[ForkService, Any, probatio.Schema | probatio.All[Any]], ...] = (
    (ForkService.LOG_BATH, _log_bath, LOG_BATH_SCHEMA),
    (ForkService.LOG_GROWTH, _log_growth, LOG_GROWTH_SCHEMA),
    (ForkService.LOG_MILESTONE, _log_milestone, LOG_MILESTONE_SCHEMA),
    (ForkService.LOG_VACCINE, _log_vaccine, LOG_VACCINE_SCHEMA),
    (ForkService.LOG_JOY, _log_joy, LOG_JOY_SCHEMA),
    (ForkService.ADD_MEDICINE, _add_medicine, ADD_MEDICINE_SCHEMA),
    (ForkService.ADD_FOOD, _add_food, ADD_FOOD_SCHEMA),
    (ForkService.DELETE_RECORD, _delete_record, DELETE_RECORD_SCHEMA),
    (ForkService.SYNC, _sync, ACCOUNT_SCHEMA),
    (ForkService.FORCE_RESYNC, _force_resync, ACCOUNT_SCHEMA),
    (ForkService.DISMISS_ALERT, _dismiss_alert, DISMISS_ALERT_SCHEMA),
    (ForkService.DISMISS_ALL_ALERTS, _dismiss_all_alerts, DISMISS_ALL_ALERTS_SCHEMA),
)


@callback
def async_setup_fork_services(hass: HomeAssistant) -> None:
    """Register the fork's actions alongside Will's."""
    for name, handler, schema in _ACTIONS:
        hass.services.async_register(DOMAIN, name, handler, schema=schema)
    hass.services.async_register(
        DOMAIN,
        ForkService.LIST_BABIES,
        _list_babies,
        schema=LIST_BABIES_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
