"""Fork: the buttons, numbers and selects 1.x had (extra_button.py, controls.py)."""

from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from pybabytracker import (
    Formula,
    Medication,
    Nursing,
    OtherActivity,
    OtherActivityDescription,
    Pumped,
    Sleep,
)
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.baby_tracker.const import CONF_BOTTLE_SIZE

from . import NOW, setup_integration, tick
from .factories import DEVICE_A, at
from .fake_server import FakeServer
from .helpers import posted, press

DROPS = {
    "name": "Test Drops",
    "BCObjectType": "MedicationSelection",
    "unit": "ml",
    "interval": 360,
    "newFlage": "false",
    "timestamp": "1970-01-01 00:00:00 +0000",
    "amountPerTime": 5,
    "objectID": "M0000000-0000-4000-8000-000000000001",
}
SYRUP = {
    **DROPS,
    "name": "Test Syrup",
    "amountPerTime": 10,
    "objectID": DROPS["objectID"][:-1] + "2",
}


@pytest.fixture(autouse=True)
def _start_at_now(freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to(NOW)


def _records(server: FakeServer) -> list[Any]:
    return [record for _, _, record in posted(server)]


def _state(hass: HomeAssistant, entity_id: str) -> str:
    state = hass.states.get(entity_id)
    assert state is not None, entity_id
    return state.state


async def _set(hass: HomeAssistant, domain: str, entity_id: str, **data: Any) -> None:
    service = "set_value" if domain == "number" else "select_option"
    await hass.services.async_call(domain, service, {"entity_id": entity_id, **data}, blocking=True)


async def test_start_and_end_sleep_buttons_run_a_sleep(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    server: FakeServer,
    freezer: FrozenDateTimeFactory,
) -> None:
    await press(hass, "button.baby_one_start_sleep")
    [start] = _records(server)
    assert isinstance(start, Sleep)
    assert start.is_running
    assert _state(hass, "binary_sensor.baby_one_asleep") == "on"

    freezer.tick(1800)
    await press(hass, "button.baby_one_end_sleep")
    assert _state(hass, "binary_sensor.baby_one_asleep") == "off"


async def test_end_sleep_without_a_running_sleep_is_refused(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    with pytest.raises(ServiceValidationError):
        await press(hass, "button.baby_one_end_sleep")


async def test_the_nursing_buttons_time_a_feed(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    server: FakeServer,
    freezer: FrozenDateTimeFactory,
) -> None:
    await press(hass, "button.baby_one_start_nursing_left")
    freezer.tick(600)
    await press(hass, "button.baby_one_start_nursing_right")
    freezer.tick(300)
    await press(hass, "button.baby_one_end_nursing")

    [record] = _records(server)
    assert isinstance(record, Nursing)
    assert _state(hass, "binary_sensor.baby_one_nursing") == "off"


async def test_bottle_size_and_type_change_what_the_bottle_button_logs(
    hass: HomeAssistant, init_integration: MockConfigEntry, server: FakeServer
) -> None:
    # The tests' home is metric, so the bottle starts at 120 mL.
    assert _state(hass, "number.baby_one_bottle_size") == "120"
    assert _state(hass, "select.baby_one_bottle_type") == "formula"

    await _set(hass, "number", "number.baby_one_bottle_size", value=180)
    await press(hass, "button.baby_one_bottle")
    await _set(hass, "select", "select.baby_one_bottle_type", option="pumped")
    await press(hass, "button.baby_one_bottle")

    formula, pumped = _records(server)
    assert isinstance(formula, Formula)
    assert isinstance(pumped, Pumped)
    assert formula.volume is not None
    assert formula.volume.value == 180
    assert init_integration.options[CONF_BOTTLE_SIZE] == 180
    # Both babies share the one bottle the options describe.
    assert _state(hass, "number.baby_two_bottle_size") == "180.0"


async def test_give_medicine_logs_the_chosen_medicine_at_its_usual_dose(
    hass: HomeAssistant, server: FakeServer, mock_config_entry: MockConfigEntry
) -> None:
    server.add_record(
        DEVICE_A,
        "Medication",
        "D0000000-0000-4000-8000-000000000001",
        when=at(30),
        amount=5,
        medicationSelection=DROPS,
    )
    server.add_record(
        DEVICE_A,
        "Medication",
        "D0000000-0000-4000-8000-000000000002",
        when=at(60),
        amount=10,
        medicationSelection=SYRUP,
    )
    await setup_integration(hass, mock_config_entry)
    select = hass.states.get("select.baby_one_medicine")
    assert select is not None
    assert set(select.attributes["options"]) == {"Test Drops", "Test Syrup"}

    await _set(hass, "select", "select.baby_one_medicine", option="Test Syrup")
    assert _state(hass, "number.baby_one_medicine_amount") == "10.0"
    await press(hass, "button.baby_one_give_medicine")

    await _set(hass, "number", "number.baby_one_medicine_amount", value=2.5)
    await press(hass, "button.baby_one_give_medicine")

    first, second = [r for r in _records(server) if isinstance(r, Medication)]
    assert (first.medicine_name, first.amount) == ("Test Syrup", 10)
    assert (second.medicine_name, second.amount) == ("Test Syrup", 2.5)


async def test_give_medicine_without_any_medicine_is_refused(
    hass: HomeAssistant, init_integration: MockConfigEntry, server: FakeServer
) -> None:
    with pytest.raises(ServiceValidationError) as err:
        await press(hass, "button.baby_one_give_medicine")
    assert err.value.translation_key == "no_medicine"
    assert _records(server) == []


async def test_tummy_time_logs_the_set_minutes(
    hass: HomeAssistant, init_integration: MockConfigEntry, server: FakeServer
) -> None:
    assert _state(hass, "number.baby_one_tummy_time_minutes") == "15"
    await _set(hass, "number", "number.baby_one_tummy_time_minutes", value=20)
    await press(hass, "button.baby_one_log_tummy_time")

    [record] = _records(server)
    assert isinstance(record, OtherActivity)
    assert (record.activity_name, record.duration) == ("Tummy Time", 20)


async def test_log_bath_adds_the_bath_type_once(
    hass: HomeAssistant, init_integration: MockConfigEntry, server: FakeServer
) -> None:
    await press(hass, "button.baby_one_log_bath")
    await tick(hass)
    await press(hass, "button.baby_one_log_bath")

    records = _records(server)
    assert [type(r) for r in records] == [OtherActivityDescription, OtherActivity, OtherActivity]
    assert {r.activity_name for r in records[1:]} == {"Bath"}
    assert _state(hass, "sensor.baby_one_bath") == NOW.isoformat()


async def test_undo_last_deletes_the_babys_newest_record(
    hass: HomeAssistant, init_integration: MockConfigEntry, server: FakeServer
) -> None:
    await press(hass, "button.baby_one_wet_diaper")
    await press(hass, "button.baby_one_undo_last_entry")

    assert [op for _, op, _ in posted(server)] == [0, 2]


async def test_sync_now_and_force_resync_belong_to_the_account(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    await press(hass, "button.baby_tracker_account_sync_now")

    await press(hass, "button.baby_tracker_account_force_resync")
    await hass.async_block_till_done()

    assert init_integration.state is ConfigEntryState.LOADED
    assert _state(hass, "sensor.baby_one_last_diaper") is not None
