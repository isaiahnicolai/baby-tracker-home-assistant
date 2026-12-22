"""Fork: the alert, night mode and nursing binary sensors 1.x had (alerts.py, tracking.py).

The fixture babies were born 2026-09-01, so at ``NOW`` (08:00 in the tests' Pacific time zone,
whose units are metric) they're 55 days old: a feed is overdue after 4.5 hours, a poop after 48,
and one sleep is long after 6.
"""

from datetime import datetime, timedelta
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.baby_tracker.alerts import DATA_ALERTS, is_night
from custom_components.baby_tracker.const import DOMAIN
from custom_components.baby_tracker.fork_options import CONF_TRACKING

from . import NOW, setup_integration, tick
from .factories import DEVICE_A, volume
from .fake_server import FakeServer
from .helpers import device_id, entry_with_options

FEEDING_OVERDUE = "binary_sensor.baby_one_feeding_overdue"
NO_POOP = "binary_sensor.baby_one_no_poop"
LOW_WET = "binary_sensor.baby_one_low_wet_diapers"
FEVER = "binary_sensor.baby_one_fever"
LONG_SLEEP = "binary_sensor.baby_one_long_sleep"
NIGHT_MODE = "binary_sensor.baby_one_night_mode"
NURSING = "binary_sensor.baby_one_nursing"


def _id(n: int) -> str:
    return f"A1000000-0000-4000-8000-{n:012d}"


def _before(**kwargs: float) -> datetime:
    return NOW - timedelta(**kwargs)


@pytest.fixture(autouse=True)
def _start_at_now(freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to(NOW)


def _state(hass: HomeAssistant, entity_id: str) -> str:
    state = hass.states.get(entity_id)
    assert state is not None, entity_id
    return state.state


def _attrs(hass: HomeAssistant, entity_id: str) -> dict[str, Any]:
    state = hass.states.get(entity_id)
    assert state is not None, entity_id
    return dict(state.attributes)


def _formula(server: FakeServer, n: int, when: datetime) -> None:
    server.add_record(DEVICE_A, "Formula", _id(n), when=when, amount=volume(4))


def test_night_hours_can_wrap_past_midnight() -> None:
    assert is_night(23, 19, 7)
    assert is_night(3, 19, 7)
    assert not is_night(12, 19, 7)
    assert is_night(14, 13, 15)
    assert not is_night(15, 13, 15)


async def test_a_feed_longer_ago_than_the_age_threshold_is_overdue(
    hass: HomeAssistant, server: FakeServer, mock_config_entry: MockConfigEntry
) -> None:
    _formula(server, 1, _before(hours=5))
    await setup_integration(hass, mock_config_entry)

    assert _state(hass, FEEDING_OVERDUE) == "on"
    attrs = _attrs(hass, FEEDING_OVERDUE)
    assert (attrs["threshold"], attrs["current_value"]) == (4.5, 5.0)
    assert (attrs["age_bracket"], attrs["baby_age_days"]) == ("31-90d", 55)
    assert attrs["device_class"] == "problem"


async def test_a_recent_feed_is_not_overdue_and_the_minute_tick_turns_it_on(
    hass: HomeAssistant,
    server: FakeServer,
    mock_config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    _formula(server, 1, _before(hours=4))
    await setup_integration(hass, mock_config_entry)
    assert _state(hass, FEEDING_OVERDUE) == "off"

    freezer.tick(timedelta(minutes=31))
    await tick(hass, 1)

    assert _state(hass, FEEDING_OVERDUE) == "on"


async def test_the_options_hours_replace_the_age_threshold(
    hass: HomeAssistant, server: FakeServer
) -> None:
    _formula(server, 1, _before(hours=5))
    await entry_with_options(hass, {"feeding_overdue_hours": 6})

    assert _state(hass, FEEDING_OVERDUE) == "off"
    assert _attrs(hass, FEEDING_OVERDUE)["age_bracket"] == "custom"


async def test_an_activity_not_logged_for_two_weeks_keeps_its_alerts_off(
    hass: HomeAssistant, server: FakeServer, mock_config_entry: MockConfigEntry
) -> None:
    _formula(server, 1, _before(days=15))
    await setup_integration(hass, mock_config_entry)

    assert _state(hass, FEEDING_OVERDUE) == "off"
    attrs = _attrs(hass, FEEDING_OVERDUE)
    assert attrs["reason"] == "not_tracked"
    assert attrs["raw_condition"] is False


async def test_tracking_set_by_hand_wins_over_detection(
    hass: HomeAssistant, server: FakeServer
) -> None:
    _formula(server, 1, _before(hours=5))
    await entry_with_options(hass, {CONF_TRACKING: {"11111111-AAAA-4AAA-8AAA-000000000001": []}})

    assert _state(hass, FEEDING_OVERDUE) == "off"
    assert _attrs(hass, FEEDING_OVERDUE)["reason"] == "not_tracked"


async def test_a_dismissed_alert_stays_off_until_its_condition_clears(
    hass: HomeAssistant, server: FakeServer, mock_config_entry: MockConfigEntry
) -> None:
    _formula(server, 1, _before(hours=5))
    await setup_integration(hass, mock_config_entry)

    assert hass.data[DATA_ALERTS][FEEDING_OVERDUE].async_dismiss()
    assert _state(hass, FEEDING_OVERDUE) == "off"
    assert _attrs(hass, FEEDING_OVERDUE)["dismissed"] is True

    # A feed clears it; the next overdue feed is a new episode.
    _formula(server, 2, NOW)
    await tick(hass)
    assert _attrs(hass, FEEDING_OVERDUE)["dismissed"] is False


async def test_no_poop_counts_from_the_last_dirty_or_mixed_diaper(
    hass: HomeAssistant, server: FakeServer, mock_config_entry: MockConfigEntry
) -> None:
    server.add_record(DEVICE_A, "Diaper", _id(1), when=_before(hours=49), status=2)
    server.add_record(DEVICE_A, "Diaper", _id(2), when=_before(hours=1), status=0)
    await setup_integration(hass, mock_config_entry)

    assert _state(hass, NO_POOP) == "on"
    assert _attrs(hass, NO_POOP)["threshold"] == 48


async def test_a_fever_counts_only_from_a_reading_in_the_last_day(
    hass: HomeAssistant,
    server: FakeServer,
    mock_config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    server.add_record(
        DEVICE_A, "Temperature", _id(1), when=_before(hours=1), temp=100.6, isEnglishScale=1
    )
    await setup_integration(hass, mock_config_entry)
    assert _state(hass, FEVER) == "on"
    # In Home Assistant's unit: 100.6 °F is 38.1 °C, over 38.
    assert _attrs(hass, FEVER)["current_value"] == 38.1
    assert _attrs(hass, FEVER)["threshold"] == 38.0

    freezer.tick(timedelta(hours=24))
    await tick(hass, 1)
    assert _state(hass, FEVER) == "off"


async def test_a_long_running_sleep_turns_on_long_sleep(
    hass: HomeAssistant, server: FakeServer, mock_config_entry: MockConfigEntry
) -> None:
    server.add_record(DEVICE_A, "Sleep", _id(1), when=_before(hours=7), duration=0)
    await setup_integration(hass, mock_config_entry)

    assert _state(hass, LONG_SLEEP) == "on"
    assert _attrs(hass, LONG_SLEEP)["threshold"] == 6.0
    # 08:00 is daytime.
    assert _state(hass, NIGHT_MODE) == "off"


async def test_night_mode_is_on_for_a_sleep_during_night_hours(
    hass: HomeAssistant,
    server: FakeServer,
    mock_config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    server.add_record(DEVICE_A, "Sleep", _id(1), when=_before(hours=1), duration=0)
    await setup_integration(hass, mock_config_entry)

    freezer.tick(timedelta(hours=13))  # 21:00
    await tick(hass, 1)

    assert _state(hass, NIGHT_MODE) == "on"
    attrs = _attrs(hass, NIGHT_MODE)
    assert (attrs["night_start_hour"], attrs["night_end_hour"]) == (19, 7)
    assert attrs["current_duration"] == 840


async def test_low_wet_diapers_is_judged_from_8_pm(
    hass: HomeAssistant,
    server: FakeServer,
    mock_config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    server.add_record(DEVICE_A, "Diaper", _id(1), when=_before(hours=1), status=0)
    await setup_integration(hass, mock_config_entry)
    assert _state(hass, LOW_WET) == "off"

    freezer.tick(timedelta(hours=12, minutes=30))  # 20:30
    await tick(hass, 1)

    assert _state(hass, LOW_WET) == "on"
    attrs = _attrs(hass, LOW_WET)
    assert (attrs["current_value"], attrs["threshold"]) == (1, 4)


async def test_nursing_is_on_while_the_timer_runs(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    assert _state(hass, NURSING) == "off"

    baby = device_id(hass, "11111111-AAAA-4AAA-8AAA-000000000001")
    await hass.services.async_call(
        DOMAIN, "start_nursing", {"device_id": baby, "side": "left"}, blocking=True
    )

    assert _state(hass, NURSING) == "on"
    attrs = _attrs(hass, NURSING)
    assert attrs["side"] == "left"
    assert attrs["started_at"] == NOW.isoformat()
