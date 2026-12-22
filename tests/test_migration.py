"""HACS only: entries and entities saved by earlier versions are migrated.

Baby Tracker 1.x (config entry versions 1 and 2) kept its own SQLite copy of the account and keyed
its registry by the account's email; ``legacy.py`` moves those entries to this version.
"""

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.baby_tracker.const import (
    CONF_DEVICE_UUID,
    CONFIG_ENTRY_MINOR_VERSION,
    CONFIG_ENTRY_VERSION,
    DOMAIN,
    account_identifier,
)
from custom_components.baby_tracker.legacy import new_unique_id
from custom_components.baby_tracker.timer_state import nursing_storage_key

from . import ENTRY_ID, NOW, PASSWORD, sync_interval, tick
from .factories import BABY_ONE_ID, BABY_TWO_ID
from .fake_server import FakeServer
from .helpers import LEGACY_INTERVAL, entry_with_options

EMAIL = "Parent@Example.com"  # 1.x kept the address as typed in its unique IDs
OLD = f"{DOMAIN}_{EMAIL}_"


@pytest.fixture(autouse=True)
def _start_at_now(freezer: FrozenDateTimeFactory) -> None:
    """Freeze the clock at NOW before anything is set up."""
    freezer.move_to(NOW)


async def _setup_entry(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def legacy_entry(hass: HomeAssistant, *, version: int = 2, device: bool = True) -> MockConfigEntry:
    """An entry as Baby Tracker 1.x saved it."""
    data: dict[str, Any] = {
        CONF_EMAIL: EMAIL,
        CONF_PASSWORD: PASSWORD,
        "scan_interval": 15,
        "unit_system": "imperial",
    }
    if device:
        data[CONF_DEVICE_UUID] = "0F0F0F0F-1111-4222-8333-444444444444"
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Baby Tracker",
        unique_id=EMAIL,
        entry_id=ENTRY_ID,
        version=version,
        minor_version=1,
        data=data,
    )
    entry.add_to_hass(hass)
    return entry


def old_device(hass: HomeAssistant, entry: MockConfigEntry, suffix: str, name: str) -> str:
    return (
        dr.async_get(hass)
        .async_get_or_create(
            config_entry_id=entry.entry_id, identifiers={(DOMAIN, f"{EMAIL}_{suffix}")}, name=name
        )
        .id
    )


def old_entity(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    domain: str,
    rest: str,
    object_id: str,
    device_id: str | None = None,
) -> er.RegistryEntry:
    return er.async_get(hass).async_get_or_create(
        domain,
        DOMAIN,
        f"{OLD}{rest}",
        config_entry=entry,
        device_id=device_id,
        suggested_object_id=object_id,
    )


# --- the unique ID mapping ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("old", "new", "shared"),
    [
        (f"{BABY_ONE_ID}_last_diaper", f"{BABY_ONE_ID}_last_diaper", False),
        (f"{BABY_ONE_ID}_last_feeding", f"{BABY_ONE_ID}_last_feed", False),
        (f"{BABY_ONE_ID}_diaper_count", f"{BABY_ONE_ID}_diaper_count", False),
        (f"{BABY_ONE_ID}_bottle_ml", f"{BABY_ONE_ID}_bottle_ml", False),
        (f"{BABY_ONE_ID}_last_feeding_time", "", False),
        ("system_pending_uploads", "", False),
        (f"{BABY_ONE_ID}_head", f"{BABY_ONE_ID}_head_circumference", False),
        (f"{BABY_ONE_ID}_add_wet_diaper", f"{BABY_ONE_ID}_wet_diaper", False),
        (f"{BABY_ONE_ID}_start_sleep", f"{BABY_ONE_ID}_start_sleep", False),
        (f"{BABY_ONE_ID}_weight_percentile", f"{BABY_ONE_ID}_weight_percentile", False),
        (f"{BABY_ONE_ID}_last_pump", f"{ENTRY_ID}_last_pump", True),
        ("system_next_feed_due", f"{ENTRY_ID}_next_feed_due", False),
        ("sync_now", f"{ENTRY_ID}_sync_now", False),
        ("force_resync", f"{ENTRY_ID}_force_resync", False),
        # Fork: the alerts, controls and buttons keep their keys (step 4).
        (f"{BABY_ONE_ID}_feeding_overdue", f"{BABY_ONE_ID}_feeding_overdue", False),
        (f"{BABY_ONE_ID}_bottle_size", f"{BABY_ONE_ID}_bottle_size", False),
        (f"{BABY_ONE_ID}_bottle_type", f"{BABY_ONE_ID}_bottle_type", False),
        (f"{BABY_ONE_ID}_give_medicine", f"{BABY_ONE_ID}_give_medicine", False),
        (f"{BABY_ONE_ID}_add_3oz_bottle", "", False),
        (f"{BABY_ONE_ID}_add_8oz_bottle", "", False),
        (f"{BABY_ONE_ID}_give_tylenol", "", False),
        # Fork: the calendar, the Activity event and the images keep their keys (step 5).
        (f"{BABY_ONE_ID}_activity_calendar", f"{BABY_ONE_ID}_activity_calendar", False),
        (f"{BABY_ONE_ID}_activity", f"{BABY_ONE_ID}_activity", False),
        (f"{BABY_ONE_ID}_photo", f"{BABY_ONE_ID}_photo", False),
        (f"{BABY_ONE_ID}_photo_landscape", f"{BABY_ONE_ID}_photo_landscape", False),
        (f"{BABY_ONE_ID}_latest_photo", f"{BABY_ONE_ID}_latest_photo", False),
    ],
)
def test_a_1x_unique_id_maps_to_its_new_form(old: str, new: str, shared: bool) -> None:
    assert new_unique_id(ENTRY_ID, EMAIL, f"{OLD}{old}") == (new, shared)


@pytest.mark.parametrize(
    "unique_id",
    [
        f"{BABY_ONE_ID}_last_diaper",  # already 2.0's form
        f"{DOMAIN}_other@example.com_{BABY_ONE_ID}_last_diaper",  # another account's
        f"{OLD}baby_one_last_diaper",  # keyed by a name, from before 1.x used baby IDs
    ],
)
def test_other_unique_ids_are_left_alone(unique_id: str) -> None:
    assert new_unique_id(ENTRY_ID, EMAIL, unique_id) == (None, False)


# --- a 1.x entry is migrated --------------------------------------------------------------------


async def test_a_1x_entry_keeps_its_entity_ids_and_moves_to_the_new_keys(
    hass: HomeAssistant, server: FakeServer
) -> None:
    entry = legacy_entry(hass)
    baby = old_device(hass, entry, BABY_ONE_ID, "Baby One")
    old_device(hass, entry, "system", "Baby Tracker")
    feed = old_entity(
        hass, entry, "sensor", f"{BABY_ONE_ID}_last_feeding", "baby_one_last_feeding", baby
    )
    diaper = old_entity(
        hass, entry, "sensor", f"{BABY_ONE_ID}_last_diaper", "baby_one_last_diaper", baby
    )
    due = old_entity(hass, entry, "sensor", "system_next_feed_due", "next_feed_due")

    await _setup_entry(hass, entry)

    assert entry.state is ConfigEntryState.LOADED
    assert (entry.version, entry.minor_version) == (
        CONFIG_ENTRY_VERSION,
        CONFIG_ENTRY_MINOR_VERSION,
    )
    registry = er.async_get(hass)
    assert (
        registry.async_get_entity_id("sensor", DOMAIN, f"{BABY_ONE_ID}_last_feed") == feed.entity_id
    )
    assert (
        registry.async_get_entity_id("sensor", DOMAIN, f"{BABY_ONE_ID}_last_diaper")
        == diaper.entity_id
    )
    assert (
        registry.async_get_entity_id("sensor", DOMAIN, f"{ENTRY_ID}_next_feed_due") == due.entity_id
    )
    assert hass.states.get("sensor.baby_one_last_feeding") is not None
    assert hass.states.get("sensor.baby_one_last_diaper") is not None
    # Each baby has one device, the one 1.x made, now under the baby's ID.
    devices = dr.async_get(hass)
    assert devices.async_get_device_by_identifier((DOMAIN, BABY_ONE_ID), ENTRY_ID).id == baby
    assert (
        devices.async_get_device_by_identifier((DOMAIN, f"{EMAIL}_{BABY_ONE_ID}"), ENTRY_ID) is None
    )
    assert devices.async_get_device_by_identifier((DOMAIN, account_identifier(ENTRY_ID)), ENTRY_ID)


async def test_the_sync_device_is_kept_and_1x_settings_stay(
    hass: HomeAssistant, server: FakeServer
) -> None:
    entry = legacy_entry(hass)
    await _setup_entry(hass, entry)
    assert entry.data[CONF_DEVICE_UUID] == "0F0F0F0F-1111-4222-8333-444444444444"
    assert entry.data["unit_system"] == "imperial"


async def test_a_version_1_entry_without_a_device_gets_its_own(
    hass: HomeAssistant, server: FakeServer
) -> None:
    entry = legacy_entry(hass, version=1, device=False)
    await _setup_entry(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data[CONF_DEVICE_UUID]
    assert entry.version == CONFIG_ENTRY_VERSION


async def test_the_last_pump_of_every_baby_becomes_the_accounts_one(
    hass: HomeAssistant, server: FakeServer
) -> None:
    entry = legacy_entry(hass)
    first = old_entity(hass, entry, "sensor", f"{BABY_ONE_ID}_last_pump", "baby_one_last_pump")
    second = old_entity(hass, entry, "sensor", f"{BABY_TWO_ID}_last_pump", "baby_two_last_pump")

    await _setup_entry(hass, entry)

    registry = er.async_get(hass)
    kept = registry.async_get_entity_id("sensor", DOMAIN, f"{ENTRY_ID}_last_pump")
    left = [e for e in (first.entity_id, second.entity_id) if registry.async_get(e) is not None]
    assert left == [kept]


async def test_the_1x_files_are_removed(
    hass: HomeAssistant, server: FakeServer, hass_storage: dict[str, Any]
) -> None:
    database = hass.config.path("baby_tracker.db")

    def make_files() -> None:
        for suffix in ("", "-wal"):
            Path(database + suffix).write_text("1.x")

    await hass.async_add_executor_job(make_files)
    hass_storage[nursing_storage_key(ENTRY_ID)] = {
        "version": 1,
        "minor_version": 1,
        "key": nursing_storage_key(ENTRY_ID),
        "data": {"Baby One": {"side": "left", "start": "2026-10-25T14:00:00"}},
    }
    entry = legacy_entry(hass)

    await _setup_entry(hass, entry)

    assert entry.state is ConfigEntryState.LOADED

    def left() -> list[str]:
        return [suffix for suffix in ("", "-wal") if Path(database + suffix).exists()]

    assert await hass.async_add_executor_job(left) == []


async def test_an_entry_already_on_this_version_is_not_touched(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    assert init_integration.version == CONFIG_ENTRY_VERSION


# --- polling ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "options",
    [{}, {LEGACY_INTERVAL: 1}, {LEGACY_INTERVAL: 15}, {LEGACY_INTERVAL: 1440}],
    ids=["no-options", "legacy-1-minute", "legacy-15-minutes", "legacy-a-day"],
)
async def test_polling_is_five_minutes_whatever_an_old_install_saved(
    hass: HomeAssistant, server: FakeServer, options: dict[str, Any]
) -> None:
    await entry_with_options(hass, options)

    assert await sync_interval(hass, server) == timedelta(minutes=5)


async def test_a_legacy_interval_does_not_make_syncs_run_early(
    hass: HomeAssistant, server: FakeServer
) -> None:
    await entry_with_options(hass, {LEGACY_INTERVAL: 1})
    calls = server.device_list_calls

    await tick(hass, minutes=1)
    await tick(hass, minutes=2)
    assert server.device_list_calls == calls  # nothing synced before five minutes

    await tick(hass, minutes=5)
    assert server.device_list_calls == calls + 1


async def test_a_legacy_interval_does_not_make_syncs_slower(
    hass: HomeAssistant, server: FakeServer
) -> None:
    await entry_with_options(hass, {LEGACY_INTERVAL: 1440})
    calls = server.device_list_calls

    await tick(hass, minutes=5)

    assert server.device_list_calls == calls + 1


async def test_no_update_listener_is_left_to_apply_an_interval(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    assert not init_integration.update_listeners


async def test_an_entry_from_a_newer_version_fails_to_migrate(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    newer = MockConfigEntry(
        domain=DOMAIN,
        title=EMAIL,
        unique_id=EMAIL,
        version=CONFIG_ENTRY_VERSION + 1,
        data=dict(mock_config_entry.data),
    )
    newer.add_to_hass(hass)
    await _setup_entry(hass, newer)
    assert newer.state is ConfigEntryState.MIGRATION_ERROR


async def test_a_new_entry_is_created_at_the_current_version(
    hass: HomeAssistant, server: FakeServer
) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_EMAIL: EMAIL, CONF_PASSWORD: PASSWORD}
    )
    await hass.async_block_till_done()
    assert (result["result"].version, result["result"].minor_version) == (
        CONFIG_ENTRY_VERSION,
        CONFIG_ENTRY_MINOR_VERSION,
    )
