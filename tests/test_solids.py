"""Fork: the log_solids action, as the Procare to Baby Tracker integration calls it."""

from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from pybabytracker import OtherFeed
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.baby_tracker.const import DOMAIN

from . import NOW
from .factories import BABY_ONE_ID
from .fake_server import FakeServer
from .helpers import device_id, posted

MEAL_ID = "6F1C2A3E-0000-4000-8000-0000000000AA"


@pytest.fixture(autouse=True)
def _start_at_now(freezer: FrozenDateTimeFactory) -> None:
    """Freeze the clock at NOW before anything is set up."""
    freezer.move_to(NOW)


async def _log(hass: HomeAssistant, food: str, **extra: Any) -> None:
    data = {"device_id": device_id(hass, BABY_ONE_ID), "food": food, **extra}
    await hass.services.async_call(DOMAIN, "log_solids", data, blocking=True)


def _feeds(server: FakeServer) -> list[OtherFeed]:
    return [r for _, _, r in posted(server) if isinstance(r, OtherFeed)]


async def test_log_solids_logs_a_built_in_food_with_defaults(
    hass: HomeAssistant, init_integration: MockConfigEntry, server: FakeServer
) -> None:
    await _log(hass, "water")

    [(_, _, record)] = posted(server)
    assert isinstance(record, OtherFeed)
    assert record.food_name == "Water"
    assert (record.quantity, record.unit, record.time) == (1, "serving", NOW)
    assert record.note == "Added from Home Assistant"


async def test_a_new_food_is_added_to_the_list_first(
    hass: HomeAssistant, init_integration: MockConfigEntry, server: FakeServer
) -> None:
    await _log(hass, "Mashed Peas", amount=2, unit="Tsp", note="Ate most")

    kinds = [record.record_type for _, _, record in posted(server)]
    assert kinds == ["OtherFeedSelection", "OtherFeed"]
    [feed] = _feeds(server)
    assert feed.food_name == "Mashed Peas"
    assert (feed.quantity, feed.unit, feed.note) == (2, "Tsp", "Ate most")


async def test_a_known_food_is_matched_ignoring_case_and_not_added_again(
    hass: HomeAssistant, init_integration: MockConfigEntry, server: FakeServer
) -> None:
    await _log(hass, "Mashed Peas")
    await _log(hass, "mashed peas")

    kinds = [record.record_type for _, _, record in posted(server)]
    assert kinds == ["OtherFeedSelection", "OtherFeed", "OtherFeed"]
    assert {feed.food_name for feed in _feeds(server)} == {"Mashed Peas"}


async def test_foods_of_one_meal_share_its_id(
    hass: HomeAssistant, init_integration: MockConfigEntry, server: FakeServer
) -> None:
    await _log(hass, "Water", meal_id=MEAL_ID.lower())
    await _log(hass, "Juice", meal_id=MEAL_ID)

    assert [feed.meal_id for feed in _feeds(server)] == [MEAL_ID, MEAL_ID]


async def test_the_same_record_id_twice_posts_once(
    hass: HomeAssistant, init_integration: MockConfigEntry, server: FakeServer
) -> None:
    """Test a retry with the record ID, as the Procare integration sends, adds nothing."""
    object_id = "6F1C2A3E-0000-4000-8000-000000000003"
    await _log(hass, "Water", object_id=object_id, time="2026-10-26T12:00:00+00:00")
    await _log(hass, "Water", object_id=object_id, time="2026-10-26T12:00:00+00:00")

    [feed] = _feeds(server)
    assert feed.object_id == object_id
    assert feed.time is not None
    assert feed.time.isoformat() == "2026-10-26T12:00:00+00:00"


@pytest.mark.parametrize(
    ("extra", "key"),
    [
        ({"food": " "}, "invalid_food_name"),
        ({"food": "x" * 51}, "invalid_food_name"),
        ({"amount": 0}, "invalid_amount"),
        ({"amount": 1001}, "invalid_amount"),
        ({"unit": " "}, "invalid_food_unit"),
    ],
)
async def test_bad_input_is_refused_with_nothing_posted(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    server: FakeServer,
    extra: dict[str, Any],
    key: str,
) -> None:
    data = {"food": "Water", **extra}
    food = data.pop("food")
    with pytest.raises(ServiceValidationError) as err:
        await _log(hass, food, **data)

    assert err.value.translation_key == key
    assert posted(server) == []
