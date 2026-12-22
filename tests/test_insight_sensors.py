"""The insight sensors 1.x showed (insight_sensor.py), fed by predictions.py from synced records.

The fixture babies are boys born 2026-09-01, so at ``NOW`` they are 55 days old.
"""

from datetime import timedelta
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pybabytracker import OtherFeed
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.baby_tracker.predictions import is_bottle_feed

from . import NOW, setup_integration
from .factories import DEVICE_A, volume
from .fake_server import FakeServer

FIRST_SMILE = "EasyLogSeed56cc56b0-894f-11e2-9e96-0800200c9a66"  # a built-in milestone
HEP_B = "EasyLogSeed001ddeae8f0-8805-11e2-9e96-0800200c9a66"  # a built-in vaccine


def _id(n: int) -> str:
    return f"F0000000-0000-4000-8000-{n:012d}"


def _before(**kwargs: float):  # type: ignore[no-untyped-def]
    return NOW - timedelta(**kwargs)


def _weight(kg: float) -> dict[str, Any]:
    return {"BCObjectType": "WeightMeasure", "englishMeasure": "false", "value": kg}


@pytest.fixture(autouse=True)
def _start_at_now(freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to(NOW)


def _value(hass: HomeAssistant, entity_id: str) -> str:
    state = hass.states.get(entity_id)
    assert state is not None, entity_id
    return state.state


def _attrs(hass: HomeAssistant, entity_id: str) -> dict[str, Any]:
    state = hass.states.get(entity_id)
    assert state is not None, entity_id
    return dict(state.attributes)


def test_a_drink_from_the_bottle_screen_is_a_bottle_feed() -> None:
    def feed(**fields: Any) -> OtherFeed:
        return OtherFeed.from_payload({"objectID": _id(1), **fields})

    assert is_bottle_feed(feed(feedType={"objectID": "x", "name": "Tea", "bottle": "true"}))
    assert is_bottle_feed(feed(feedType={"objectID": "x", "name": "Tea", "bottle": True}))
    assert not is_bottle_feed(feed(feedType={"objectID": "x", "name": "Peas", "bottle": "false"}))
    # A built-in drink, embedded without its flag, is still a drink.
    water = "EasyLogSeed9500c2a0-8c55-11e2-9e96-0800200c9a66"
    assert is_bottle_feed(feed(feedType={"objectID": water, "name": "Water"}))
    assert not is_bottle_feed(feed(feedType={"objectID": "x", "name": "Cereal"}))


async def test_the_next_feed_follows_the_pattern_of_feeds(
    hass: HomeAssistant, server: FakeServer, mock_config_entry: MockConfigEntry
) -> None:
    for n, hours in enumerate((13, 10, 7, 4, 1)):
        server.add_record(DEVICE_A, "Formula", _id(n), when=_before(hours=hours), amount=volume(4))
    await setup_integration(hass, mock_config_entry)

    expected = _before(hours=1) + timedelta(hours=3)
    assert dt_util.parse_datetime(_value(hass, "sensor.baby_one_next_feed")) == expected
    attrs = _attrs(hass, "sensor.baby_one_next_feed")
    assert attrs["basis"] == "history"
    assert attrs["interval_hours"] == 3.0
    assert attrs["overdue"] is False
    assert attrs["last_feed_at"] == _before(hours=1).isoformat()
    assert float(_value(hass, "sensor.baby_one_feed_interval")) == 3.0

    # The account's sensors name whichever baby is due first: Baby Two has no feeds.
    due = dt_util.parse_datetime(_value(hass, "sensor.baby_tracker_account_next_feed_due"))
    assert due == expected
    assert _attrs(hass, "sensor.baby_tracker_account_next_feed_due")["baby"] == "Baby One"
    assert _value(hass, "sensor.baby_tracker_account_next_feed_baby") == "Baby One"
    assert _value(hass, "sensor.baby_two_next_feed") == "unknown"


async def test_intake_weight_percentile_and_gain(
    hass: HomeAssistant, server: FakeServer, mock_config_entry: MockConfigEntry
) -> None:
    server.add_record(DEVICE_A, "Growth", _id(1), when=_before(days=14), weight=_weight(4.0))
    server.add_record(DEVICE_A, "Growth", _id(2), when=_before(days=2), weight=_weight(4.42))
    for n, hours in enumerate((22, 18, 14, 10, 6), start=10):
        server.add_record(
            DEVICE_A,
            "Formula",
            _id(n),
            when=_before(hours=hours),
            amount=volume(140, english=False),
        )
    await setup_integration(hass, mock_config_entry)

    # 700 ml for 4.42 kg is inside 150-200 ml/kg (663-884 ml).
    assert float(_value(hass, "sensor.baby_one_intake_24h")) == 700
    assert _value(hass, "sensor.baby_one_intake_status") == "ok"
    intake = _attrs(hass, "sensor.baby_one_intake_24h")
    assert (intake["expected_min_ml"], intake["expected_max_ml"]) == (663, 884)
    assert intake["bottle_feeds"] == 5

    percentile = float(_value(hass, "sensor.baby_one_weight_percentile"))
    assert 0 < percentile < 10  # 4.42 kg is light for a boy of nearly two months
    assert _attrs(hass, "sensor.baby_one_weight_percentile")["measured_at"] == (
        _before(days=2).isoformat()
    )
    assert _value(hass, "sensor.baby_one_length_percentile") == "unknown"

    # 420 g over 12 days is 35 g/day, the top of the 0-4 month band.
    assert float(_value(hass, "sensor.baby_one_weight_gain")) == 35.0
    assert _attrs(hass, "sensor.baby_one_weight_gain")["status"] == "ok"
    assert _value(hass, "sensor.baby_one_corrected_age") == "55"


@pytest.mark.parametrize(("wet", "status"), [(5, "ok"), (2, "low")])
async def test_diaper_adequacy_counts_the_last_day(
    hass: HomeAssistant,
    server: FakeServer,
    mock_config_entry: MockConfigEntry,
    wet: int,
    status: str,
) -> None:
    for n in range(wet):
        server.add_record(DEVICE_A, "Diaper", _id(n), when=_before(hours=n + 1), status=0)
    server.add_record(DEVICE_A, "Diaper", _id(20), when=_before(hours=30), status=0)  # too old
    await setup_integration(hass, mock_config_entry)

    assert _value(hass, "sensor.baby_one_diaper_adequacy") == status
    assert _attrs(hass, "sensor.baby_one_diaper_adequacy")["wet_count"] == wet


async def test_a_sleep_in_progress_has_an_expected_wake(
    hass: HomeAssistant, server: FakeServer, mock_config_entry: MockConfigEntry
) -> None:
    server.add_record(DEVICE_A, "Sleep", _id(1), when=_before(minutes=30), duration=0)
    await setup_integration(hass, mock_config_entry)

    wake = dt_util.parse_datetime(_value(hass, "sensor.baby_one_expected_wake"))
    assert wake is not None and wake > NOW
    assert _attrs(hass, "sensor.baby_one_expected_wake")["asleep_since"] == (
        _before(minutes=30).isoformat()
    )
    assert _value(hass, "sensor.baby_one_next_sleep") == "unknown"


async def test_awake_after_a_nap_has_a_next_sleep(
    hass: HomeAssistant, server: FakeServer, mock_config_entry: MockConfigEntry
) -> None:
    server.add_record(DEVICE_A, "Sleep", _id(1), when=_before(hours=2), duration=60)
    await setup_integration(hass, mock_config_entry)

    attrs = _attrs(hass, "sensor.baby_one_next_sleep")
    assert attrs["awake_since"] == _before(hours=1).isoformat()
    assert attrs["basis"] == "age_default"
    # 1-2 months: a 60-90 minute window.
    assert float(_value(hass, "sensor.baby_one_wake_window")) == 1.25
    assert _value(hass, "sensor.baby_one_expected_wake") == "unknown"


async def test_the_average_bedtime(
    hass: HomeAssistant, server: FakeServer, mock_config_entry: MockConfigEntry
) -> None:
    today = dt_util.start_of_local_day(dt_util.as_local(NOW).date())
    for n, days in enumerate((1, 2)):
        evening = today - timedelta(days=days) + timedelta(hours=19, minutes=30)
        server.add_record(DEVICE_A, "Sleep", _id(n), when=evening, duration=600)
    await setup_integration(hass, mock_config_entry)

    assert _value(hass, "sensor.baby_one_average_bedtime") == "7:30 PM"
    attrs = _attrs(hass, "sensor.baby_one_average_bedtime")
    assert attrs["avg_wake_time"] == "5:30 AM"
    assert attrs["avg_sleep_duration_hours"] == 10.0
    assert attrs["days_analyzed"] == 2
    assert len(attrs["per_day"]) == 2


async def test_the_next_breast_is_the_other_side(
    hass: HomeAssistant, server: FakeServer, mock_config_entry: MockConfigEntry
) -> None:
    server.add_record(
        DEVICE_A, "Nursing", _id(1), when=_before(hours=1), finishSide=1, leftDuration=10
    )
    await setup_integration(hass, mock_config_entry)

    assert _value(hass, "sensor.baby_one_which_breast_next") == "right"
    attrs = _attrs(hass, "sensor.baby_one_which_breast_next")
    assert (attrs["last_side"], attrs["last_type"]) == ("left", "nursing")
    # One parent nurses both babies, so it's the same for each.
    assert _value(hass, "sensor.baby_two_which_breast_next") == "right"


async def test_upcoming_milestones_and_vaccines_leave_out_logged_ones(
    hass: HomeAssistant, server: FakeServer, mock_config_entry: MockConfigEntry
) -> None:
    server.add_record(
        DEVICE_A,
        "Milestone",
        _id(1),
        when=_before(days=1),
        milestoneType={"objectID": FIRST_SMILE, "name": "First smile"},
    )
    server.add_record(
        DEVICE_A,
        "Vaccine",
        _id(2),
        when=_before(days=1),
        vaccineType={"objectID": HEP_B, "name": "HepB"},
    )
    await setup_integration(hass, mock_config_entry)

    milestones = _attrs(hass, "sensor.baby_one_upcoming_milestones")
    assert milestones["count"] == 19
    assert "First smile" not in [item["name"] for item in milestones["upcoming"]]
    assert len(milestones["upcoming"]) == 10
    assert _value(hass, "sensor.baby_one_upcoming_milestones") == "Babbles"
    assert _attrs(hass, "sensor.baby_one_upcoming_vaccines")["count"] == 9
    # Baby Two logged neither.
    assert _attrs(hass, "sensor.baby_two_upcoming_milestones")["count"] == 20
    assert _attrs(hass, "sensor.baby_two_upcoming_vaccines")["count"] == 10
