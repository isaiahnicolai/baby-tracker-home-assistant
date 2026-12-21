"""This fork's sensors: what Baby Tracker 1.x showed beyond Will's integration (extra_sensor.py)."""

from datetime import timedelta

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pybabytracker import UNIT_MILLILITERS, UNIT_OUNCES, Volume
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.baby_tracker.extras import feeding_threshold_hours, milliliters

from . import NOW, setup_integration
from .factories import BABY_TWO_ID, DEVICE_A, baby_payload, volume
from .fake_server import FakeServer

BABY_TWO = baby_payload("Baby Two", BABY_TWO_ID)


def _id(n: int) -> str:
    return f"E0000000-0000-4000-8000-{n:012d}"


def _before(**kwargs: float):  # type: ignore[no-untyped-def]
    return NOW - timedelta(**kwargs)


@pytest.fixture(autouse=True)
def _start_at_now(freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to(NOW)


def _value(hass: HomeAssistant, entity_id: str) -> str:
    state = hass.states.get(entity_id)
    assert state is not None, entity_id
    return state.state


def _attrs(hass: HomeAssistant, entity_id: str) -> dict:  # type: ignore[type-arg]
    state = hass.states.get(entity_id)
    assert state is not None, entity_id
    return dict(state.attributes)


def test_volumes_are_counted_in_milliliters() -> None:
    assert milliliters(None) == 0
    assert milliliters(Volume(90, UNIT_MILLILITERS)) == 90
    assert round(milliliters(Volume(1, UNIT_OUNCES)), 2) == 29.57


@pytest.mark.parametrize(
    ("days", "hours"), [(None, 3.5), (10, 3.5), (60, 4.5), (120, 5.5), (400, 6.0)]
)
def test_a_feed_is_due_sooner_for_a_younger_baby(days: int | None, hours: float) -> None:
    assert feeding_threshold_hours(days) == hours


async def test_time_since_the_last_feed_counts_up_every_minute(
    hass: HomeAssistant,
    server: FakeServer,
    mock_config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    server.add_record(DEVICE_A, "Formula", _id(1), when=_before(minutes=90), amount=volume(4))
    await setup_integration(hass, mock_config_entry)

    entity = "sensor.baby_one_time_since_last_feeding"
    assert _value(hass, entity) == "90"
    attrs = _attrs(hass, entity)
    assert attrs["friendly_time"] == "1 hour and 30 minutes ago"
    assert attrs["feeding_status"] == "Fed recently"
    assert attrs["last_feeding_type"] == "Formula"
    assert attrs["needs_feeding"] is False

    freezer.tick(timedelta(minutes=2))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert _value(hass, entity) == "92"


async def test_next_feeding_counts_down_to_the_feed_being_due(
    hass: HomeAssistant, server: FakeServer, mock_config_entry: MockConfigEntry
) -> None:
    server.add_record(DEVICE_A, "Formula", _id(1), when=_before(minutes=60), amount=volume(4))
    await setup_integration(hass, mock_config_entry)

    entity = "sensor.baby_one_next_feeding"
    left = int(_value(hass, entity))
    attrs = _attrs(hass, entity)
    assert left == int(attrs["threshold_hours"] * 60) - 60
    assert attrs["status"] in ("ok", "soon")


async def test_the_seven_day_counts_leave_out_older_records(
    hass: HomeAssistant, server: FakeServer, mock_config_entry: MockConfigEntry
) -> None:
    # The fixture's two diapers are a day old: one wet for Baby One, one dirty for Baby Two.
    server.add_record(DEVICE_A, "Diaper", _id(1), when=_before(hours=2), status=1)
    server.add_record(DEVICE_A, "Diaper", _id(2), when=_before(hours=1), status=2)
    server.add_record(DEVICE_A, "Diaper", _id(3), when=_before(days=10), status=0)
    server.add_record(DEVICE_A, "Formula", _id(4), when=_before(hours=3), amount=volume(4))
    server.add_record(
        DEVICE_A, "Pumped", _id(5), when=_before(hours=4), amount=volume(60, english=False)
    )
    await setup_integration(hass, mock_config_entry)

    assert _value(hass, "sensor.baby_one_diapers") == "3"
    assert _value(hass, "sensor.baby_one_wet_diapers") == "2"  # the wet one and the mixed one
    assert _value(hass, "sensor.baby_one_poopy_diapers") == "2"  # the dirty one and the mixed one
    assert _value(hass, "sensor.baby_one_feedings") == "2"
    bottle = _attrs(hass, "sensor.baby_one_bottle_volume")
    assert bottle["formula_amount_ml"] == pytest.approx(118.3, abs=0.1)
    assert bottle["pumped_amount_ml"] == 60
    assert bottle["window_days"] == 7
    assert _value(hass, "sensor.baby_two_diapers") == "1"


async def test_the_last_wet_and_dirty_diapers_count_a_mixed_one(
    hass: HomeAssistant, server: FakeServer, mock_config_entry: MockConfigEntry
) -> None:
    mixed = _before(minutes=30)
    server.add_record(DEVICE_A, "Diaper", _id(1), when=_before(hours=5), status=1)
    server.add_record(DEVICE_A, "Diaper", _id(2), when=mixed, status=2)
    await setup_integration(hass, mock_config_entry)

    for entity in ("sensor.baby_one_last_wet_diaper", "sensor.baby_one_last_dirty_diaper"):
        assert dt_util.parse_datetime(_value(hass, entity)) == mixed


async def test_last_bath_milestone_vaccine_and_doctor_visit(
    hass: HomeAssistant, server: FakeServer, mock_config_entry: MockConfigEntry
) -> None:
    visit = _before(days=2)
    server.add_record(DEVICE_A, "Bath", _id(1), when=_before(hours=6), note="warm")
    server.add_record(
        DEVICE_A,
        "Milestone",
        _id(2),
        when=_before(days=1),
        milestoneType={"objectID": _id(9), "name": "First smile"},
    )
    server.add_record(DEVICE_A, "DoctorVisit", _id(3), when=visit, isAppointment=1)
    await setup_integration(hass, mock_config_entry)

    assert dt_util.parse_datetime(_value(hass, "sensor.baby_one_bath")) == _before(hours=6)
    assert _attrs(hass, "sensor.baby_one_bath") == {
        "bath_type": "Bath",
        "note": "warm",
        "device_class": "timestamp",
        "friendly_name": "Baby One Bath",
    }
    assert _value(hass, "sensor.baby_one_last_milestone") == "First smile"
    assert dt_util.parse_datetime(_value(hass, "sensor.baby_one_last_doctor_visit")) == visit
    assert _attrs(hass, "sensor.baby_one_last_doctor_visit")["is_appointment"] is True
    assert _value(hass, "sensor.baby_one_last_vaccine") == "unknown"


async def test_the_account_sensors(
    hass: HomeAssistant, server: FakeServer, mock_config_entry: MockConfigEntry
) -> None:
    server.add_record(DEVICE_A, "Formula", _id(1), when=_before(hours=1), amount=volume(4))
    server.add_record(
        DEVICE_A, "Formula", _id(2), when=_before(minutes=20), baby=BABY_TWO, amount=volume(2)
    )
    server.add_record(DEVICE_A, "Sleep", _id(3), when=_before(minutes=10), duration=0)
    server.add_pump(DEVICE_A, _id(4), when=_before(hours=8), amount=volume(150, english=False))
    server.add_record(
        DEVICE_A, "Pumped", _id(5), when=_before(hours=2), amount=volume(50, english=False)
    )
    await setup_integration(hass, mock_config_entry)

    entities = {
        state.entity_id: state
        for state in hass.states.async_all("sensor")
        if state.attributes.get("per_baby") is not None
        or state.entity_id.endswith(("_babies_asleep", "_last_fed_baby", "_milk_inventory"))
    }
    by_suffix = {entity_id.rsplit(".", 1)[1]: state for entity_id, state in entities.items()}
    feeds = next(state for name, state in by_suffix.items() if name.endswith("feeds_today"))
    assert feeds.state == "3"  # two formulas and the pumped bottle
    asleep = next(state for name, state in by_suffix.items() if name.endswith("babies_asleep"))
    assert asleep.state == "1"
    assert asleep.attributes["babies"] == ["Baby One"]
    fed = next(state for name, state in by_suffix.items() if name.endswith("last_fed_baby"))
    assert fed.state == "Baby Two"
    milk = next(state for name, state in by_suffix.items() if name.endswith("milk_inventory"))
    assert milk.attributes["pumped_ml"] == 150
    assert milk.attributes["fed_ml"] == 50
