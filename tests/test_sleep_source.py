"""Fork: a baby's sleep recorded from another entity, such as an Owlet (sleep_source.py)."""

from datetime import timedelta
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pybabytracker import Sleep
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.baby_tracker.fork_options import (
    CONF_SLEEP_GAP_MINUTES,
    CONF_SLEEP_MIN_MINUTES,
    CONF_SLEEP_SOURCE_ASLEEP_STATES,
    CONF_SLEEP_SOURCE_ENTITY,
    CONF_SLEEP_SOURCES,
    CONF_TRACKED_ACTIVITIES,
    CONF_TRACKING,
)

from . import NOW
from .factories import BABY_ONE_ID, BABY_TWO_ID
from .fake_server import FakeServer
from .helpers import entry_with_options, posted

OWLET = "sensor.owlet_sleep_state"
SOURCE = "binary_sensor.baby_one_sleep_source"
OPTIONS = {
    CONF_SLEEP_SOURCES: {
        BABY_ONE_ID: {
            CONF_SLEEP_SOURCE_ENTITY: OWLET,
            CONF_SLEEP_SOURCE_ASLEEP_STATES: ["light_sleep", "deep_sleep"],
            CONF_SLEEP_GAP_MINUTES: 10,
            CONF_SLEEP_MIN_MINUTES: 5,
        }
    }
}


@pytest.fixture(autouse=True)
def _start_at_now(freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to(NOW)


async def _later(hass: HomeAssistant, freezer: FrozenDateTimeFactory, minutes: float) -> None:
    freezer.tick(timedelta(minutes=minutes))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


def _sleeps(server: FakeServer) -> list[tuple[int, Sleep]]:
    return [(op, r) for _, op, r in posted(server) if isinstance(r, Sleep)]


async def test_a_sleep_is_logged_back_dated_and_ended_when_the_entity_wakes(
    hass: HomeAssistant, server: FakeServer, freezer: FrozenDateTimeFactory
) -> None:
    hass.states.async_set(OWLET, "awake")
    await entry_with_options(hass, OPTIONS)
    asleep_at = NOW

    hass.states.async_set(OWLET, "light_sleep")
    await hass.async_block_till_done()
    assert hass.states.get(SOURCE).state == "on"  # type: ignore[union-attr]
    assert _sleeps(server) == []  # not until it has lasted the minimum

    await _later(hass, freezer, 6)
    [(_, start)] = _sleeps(server)
    assert start.time == asleep_at
    assert start.is_running
    # The note names the entity by its name.
    assert start.note == "From owlet sleep state"

    await _later(hass, freezer, 30)
    hass.states.async_set(OWLET, "awake")
    await hass.async_block_till_done()
    await _later(hass, freezer, 11)

    assert hass.states.get("binary_sensor.baby_one_asleep").state == "off"  # type: ignore[union-attr]
    assert hass.states.get(SOURCE).state == "off"  # type: ignore[union-attr]
    ended = hass.states.get("sensor.baby_one_last_sleep")
    assert ended is not None
    # Ended when the entity woke, 36 minutes in, not when the gap ran out.
    assert ended.attributes["duration_minutes"] == 36


async def test_a_short_wake_inside_the_gap_is_the_same_sleep(
    hass: HomeAssistant, server: FakeServer, freezer: FrozenDateTimeFactory
) -> None:
    hass.states.async_set(OWLET, "awake")
    await entry_with_options(hass, OPTIONS)
    hass.states.async_set(OWLET, "deep_sleep")
    await _later(hass, freezer, 6)

    hass.states.async_set(OWLET, "awake")
    await _later(hass, freezer, 3)
    hass.states.async_set(OWLET, "light_sleep")
    await _later(hass, freezer, 20)

    assert hass.states.get("binary_sensor.baby_one_asleep").state == "on"  # type: ignore[union-attr]
    assert len(_sleeps(server)) == 1


async def test_a_sleep_shorter_than_the_minimum_is_never_logged(
    hass: HomeAssistant, server: FakeServer, freezer: FrozenDateTimeFactory
) -> None:
    hass.states.async_set(OWLET, "awake")
    await entry_with_options(hass, OPTIONS)
    hass.states.async_set(OWLET, "light_sleep")
    await _later(hass, freezer, 2)
    hass.states.async_set(OWLET, "awake")
    await _later(hass, freezer, 15)

    assert _sleeps(server) == []
    assert hass.states.get(SOURCE).state == "off"  # type: ignore[union-attr]


async def test_unavailable_doesnt_end_a_sleep(
    hass: HomeAssistant, server: FakeServer, freezer: FrozenDateTimeFactory
) -> None:
    hass.states.async_set(OWLET, "awake")
    await entry_with_options(hass, OPTIONS)
    hass.states.async_set(OWLET, "light_sleep")
    await _later(hass, freezer, 6)
    hass.states.async_set(OWLET, "unavailable")
    await _later(hass, freezer, 30)

    assert hass.states.get("binary_sensor.baby_one_asleep").state == "on"  # type: ignore[union-attr]


async def test_a_baby_without_a_source_has_no_sleep_source_sensor(
    hass: HomeAssistant, server: FakeServer
) -> None:
    await entry_with_options(hass, OPTIONS)

    assert hass.states.get("binary_sensor.baby_two_sleep_source") is None


async def test_the_options_set_each_babys_source_and_tracking(
    hass: HomeAssistant, server: FakeServer
) -> None:
    entry = await entry_with_options(hass, {})
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "bottle_size": 4,
            "bottle_unit": "fl. oz.",
            "bottle_type": "formula",
            "configure_babies": True,
        },
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "baby"

    baby_one: dict[str, Any] = {
        CONF_SLEEP_SOURCE_ENTITY: OWLET,
        CONF_SLEEP_SOURCE_ASLEEP_STATES: ["light_sleep"],
        CONF_SLEEP_GAP_MINUTES: 10,
        CONF_SLEEP_MIN_MINUTES: 5,
        CONF_TRACKED_ACTIVITIES: ["auto"],
    }
    result = await hass.config_entries.options.async_configure(result["flow_id"], baby_one)
    assert result["step_id"] == "baby"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_TRACKED_ACTIVITIES: ["feeds", "diapers"]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    assert entry.options[CONF_SLEEP_SOURCES] == {
        BABY_ONE_ID: {
            CONF_SLEEP_SOURCE_ENTITY: OWLET,
            CONF_SLEEP_SOURCE_ASLEEP_STATES: ["light_sleep"],
            CONF_SLEEP_GAP_MINUTES: 10,
            CONF_SLEEP_MIN_MINUTES: 5,
        }
    }
    assert entry.options[CONF_TRACKING] == {BABY_TWO_ID: ["feeds", "diapers"]}
    # The new source took a reload, so its sensor is there.
    assert hass.states.get(SOURCE) is not None


async def test_a_source_without_asleep_states_is_refused(
    hass: HomeAssistant, server: FakeServer
) -> None:
    entry = await entry_with_options(hass, {})
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "bottle_size": 4,
            "bottle_unit": "fl. oz.",
            "bottle_type": "formula",
            "configure_babies": True,
        },
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_SLEEP_SOURCE_ENTITY: OWLET, CONF_SLEEP_SOURCE_ASLEEP_STATES: []},
    )

    assert result["errors"] == {CONF_SLEEP_SOURCE_ASLEEP_STATES: "no_asleep_states"}
