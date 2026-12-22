"""Fork: the actions 1.x had that Will's integration doesn't (fork_services.py)."""

from datetime import timedelta
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from pybabytracker import (
    OP_DELETE,
    Growth,
    Joy,
    Milestone,
    OtherActivity,
    Vaccine,
)
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.baby_tracker.const import DOMAIN

from . import NOW, setup_integration
from .factories import BABY_ONE_ID, BABY_TWO_ID, DEVICE_A, volume
from .fake_server import FakeServer
from .helpers import device_id, posted

PHONE_RECORD = "B2000000-0000-4000-8000-000000000001"
OVERDUE = "binary_sensor.baby_one_feeding_overdue"


@pytest.fixture(autouse=True)
def _start_at_now(freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to(NOW)


async def _call(hass: HomeAssistant, action: str, **data: Any) -> Any:
    return await hass.services.async_call(DOMAIN, action, data, blocking=True)


async def _baby_call(hass: HomeAssistant, action: str, **data: Any) -> None:
    await _call(hass, action, device_id=device_id(hass, BABY_ONE_ID), **data)


def _records(server: FakeServer) -> list[Any]:
    return [record for _, _, record in posted(server)]


async def test_log_bath_logs_a_timed_bath(
    hass: HomeAssistant, init_integration: MockConfigEntry, server: FakeServer
) -> None:
    await _baby_call(hass, "log_bath", minutes=12, note="Bubbles")

    bath = _records(server)[-1]
    assert isinstance(bath, OtherActivity)
    assert (bath.activity_name, bath.duration, bath.note) == ("Bath", 12, "Bubbles")


async def test_log_growth_logs_the_measurements_given(
    hass: HomeAssistant, init_integration: MockConfigEntry, server: FakeServer
) -> None:
    await _baby_call(hass, "log_growth", weight=5.2, weight_unit="kg", length=58, length_unit="cm")

    [growth] = _records(server)
    assert isinstance(growth, Growth)
    assert growth.weight_reading is not None
    assert (growth.weight_reading.value, growth.weight_reading.unit) == (5.2, "kg")
    assert growth.length_reading is not None
    assert (growth.length_reading.value, growth.length_reading.unit) == (58, "cm")
    assert growth.head_reading is None


async def test_log_growth_needs_a_measurement(
    hass: HomeAssistant, init_integration: MockConfigEntry, server: FakeServer
) -> None:
    with pytest.raises(ServiceValidationError) as err:
        await _baby_call(hass, "log_growth")

    assert err.value.translation_key == "no_growth"
    assert posted(server) == []


async def test_log_growth_refuses_a_measurement_out_of_range(
    hass: HomeAssistant, init_integration: MockConfigEntry, server: FakeServer
) -> None:
    with pytest.raises(ServiceValidationError) as err:
        await _baby_call(hass, "log_growth", weight=90, weight_unit="kg")

    assert err.value.translation_key == "invalid_growth"
    assert posted(server) == []


async def test_log_milestone_marks_a_built_in_milestone(
    hass: HomeAssistant, init_integration: MockConfigEntry, server: FakeServer
) -> None:
    await _baby_call(hass, "log_milestone", milestone="first smile")

    [milestone] = _records(server)
    assert isinstance(milestone, Milestone)
    assert milestone.milestone_name == "First smile"


async def test_log_milestone_adds_a_new_milestone_first(
    hass: HomeAssistant, init_integration: MockConfigEntry, server: FakeServer
) -> None:
    await _baby_call(hass, "log_milestone", milestone="Ate a lemon")

    selection, milestone = _records(server)
    assert selection.record_type == "MilestoneSelection"
    assert isinstance(milestone, Milestone)
    assert milestone.milestone_name == "Ate a lemon"


async def test_log_vaccine_logs_a_built_in_vaccine(
    hass: HomeAssistant, init_integration: MockConfigEntry, server: FakeServer
) -> None:
    await _baby_call(hass, "log_vaccine", vaccine="rv")

    [vaccine] = _records(server)
    assert isinstance(vaccine, Vaccine)
    assert vaccine.vaccine_name == "RV"  # the short name the list shows


async def test_log_joy_needs_a_note(
    hass: HomeAssistant, init_integration: MockConfigEntry, server: FakeServer
) -> None:
    await _baby_call(hass, "log_joy", note="Rolled over")
    with pytest.raises(ServiceValidationError) as err:
        await _baby_call(hass, "log_joy", note="  ")

    [joy] = _records(server)
    assert isinstance(joy, Joy)
    assert joy.note == "Rolled over"
    assert err.value.translation_key == "empty_joy"


async def test_add_medicine_lists_it_for_log_medicine(
    hass: HomeAssistant, init_integration: MockConfigEntry, server: FakeServer
) -> None:
    entry = init_integration.entry_id
    await _call(
        hass,
        "add_medicine",
        config_entry_id=entry,
        name="Test Drops",
        unit="ml",
        dose=2.5,
        interval_hours=6,
    )
    await _baby_call(hass, "log_medicine", medicine="test drops")

    selection, dose = _records(server)
    assert selection.record_type == "MedicationSelection"
    assert dose.medicine_name == "Test Drops"
    assert dose.amount == 2.5

    with pytest.raises(ServiceValidationError) as err:
        await _call(
            hass,
            "add_medicine",
            config_entry_id=entry,
            name="TEST DROPS",
            unit="ml",
            dose=1,
            interval_hours=4,
        )
    assert err.value.translation_key == "already_listed"


async def test_add_food_lists_a_food_once(
    hass: HomeAssistant, init_integration: MockConfigEntry, server: FakeServer
) -> None:
    entry = init_integration.entry_id
    await _call(hass, "add_food", config_entry_id=entry, name="Sweet potato")
    with pytest.raises(ServiceValidationError):
        await _call(hass, "add_food", config_entry_id=entry, name="sweet potato")

    [food] = _records(server)
    assert food.record_type == "OtherFeedSelection"


async def test_delete_record_deletes_a_phones_record(
    hass: HomeAssistant, server: FakeServer, mock_config_entry: MockConfigEntry
) -> None:
    server.add_record(
        DEVICE_A, "Formula", PHONE_RECORD, when=NOW - timedelta(hours=1), amount=volume(4)
    )
    await setup_integration(hass, mock_config_entry)
    assert hass.states.get("sensor.baby_one_last_feed").state != "unknown"  # type: ignore[union-attr]

    await _call(
        hass, "delete_record", config_entry_id=mock_config_entry.entry_id, object_id=PHONE_RECORD
    )

    [(_, op, record)] = posted(server)
    assert (op, record.object_id) == (OP_DELETE, PHONE_RECORD)
    assert hass.states.get("sensor.baby_one_last_feed").state == "unknown"  # type: ignore[union-attr]


async def test_list_babies_returns_each_babys_device(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    response = await hass.services.async_call(
        DOMAIN, "list_babies", {}, blocking=True, return_response=True
    )

    babies = {baby["baby_id"]: baby for baby in response["babies"]}  # type: ignore[union-attr, index]
    assert babies[BABY_ONE_ID]["name"] == "Baby One"
    assert babies[BABY_ONE_ID]["device_id"] == device_id(hass, BABY_ONE_ID)
    assert babies[BABY_TWO_ID]["config_entry_id"] == init_integration.entry_id


async def test_sync_and_force_resync_keep_the_entry_loaded(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    await _call(hass, "sync", config_entry_id=init_integration.entry_id)
    await _call(hass, "force_resync", config_entry_id=init_integration.entry_id)
    await hass.async_block_till_done()

    assert init_integration.state is ConfigEntryState.LOADED


async def test_dismiss_alert_turns_an_alert_off(
    hass: HomeAssistant, server: FakeServer, mock_config_entry: MockConfigEntry
) -> None:
    server.add_record(
        DEVICE_A, "Formula", PHONE_RECORD, when=NOW - timedelta(hours=5), amount=volume(4)
    )
    await setup_integration(hass, mock_config_entry)
    assert hass.states.get(OVERDUE).state == "on"  # type: ignore[union-attr]

    await _call(hass, "dismiss_alert", entity_id=OVERDUE)

    assert hass.states.get(OVERDUE).state == "off"  # type: ignore[union-attr]
    with pytest.raises(ServiceValidationError):
        await _call(hass, "dismiss_alert", entity_id="sensor.baby_one_last_feed")


async def test_dismiss_all_alerts_can_be_kept_to_one_baby(
    hass: HomeAssistant, server: FakeServer, mock_config_entry: MockConfigEntry
) -> None:
    server.add_record(
        DEVICE_A, "Formula", PHONE_RECORD, when=NOW - timedelta(hours=5), amount=volume(4)
    )
    await setup_integration(hass, mock_config_entry)

    await _call(hass, "dismiss_all_alerts", device_id=device_id(hass, BABY_TWO_ID))
    assert hass.states.get(OVERDUE).state == "on"  # type: ignore[union-attr]

    await _call(hass, "dismiss_all_alerts")
    assert hass.states.get(OVERDUE).state == "off"  # type: ignore[union-attr]
