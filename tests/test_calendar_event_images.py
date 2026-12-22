"""Fork: the calendar, the Activity event entity and the extra images 1.x had (activity_log.py).

``NOW`` is 08:00 in the tests' Pacific time zone.
"""

from datetime import datetime, timedelta
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.image import async_get_image
from homeassistant.core import Event, HomeAssistant, callback
from pybabytracker import DIAPER_MIXED, DIAPER_WET, MEDIA_PHOTO, MEDIA_VIDEO
from pytest_homeassistant_custom_component.common import MockConfigEntry

from . import BABY_ONE, NOW, setup_integration, tick
from .factories import DEVICE_A, OP_DELETE, OP_UPDATE, volume
from .fake_server import FakeServer

CALENDAR = "calendar.baby_one_calendar"
ACTIVITY = "event.baby_one_activity"
LATEST_PHOTO = "image.baby_one_latest_photo"
LANDSCAPE = "image.baby_one_photo_landscape"
JPEG = b"\xff\xd8\xffinvented picture"


def _id(n: int) -> str:
    return f"C1000000-0000-4000-8000-{n:012d}"


def _before(**kwargs: float) -> datetime:
    return NOW - timedelta(**kwargs)


@pytest.fixture(autouse=True)
def _start_at_now(freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to(NOW)


def _state(hass: HomeAssistant, entity_id: str) -> Any:
    state = hass.states.get(entity_id)
    assert state is not None, entity_id
    return state


def _picture_note(*names: str, media: int = MEDIA_PHOTO) -> list[dict[str, Any]]:
    return [{"fileName": name, "mediaType": str(media), "objectID": name} for name in names]


async def _events(hass: HomeAssistant, start: datetime, end: datetime) -> list[dict[str, Any]]:
    response = await hass.services.async_call(
        "calendar",
        "get_events",
        {"entity_id": CALENDAR, "start_date_time": start, "end_date_time": end},
        blocking=True,
        return_response=True,
    )
    assert response is not None
    events = response[CALENDAR]["events"]  # type: ignore[index]
    assert isinstance(events, list)
    return events


@pytest.fixture
def fired(hass: HomeAssistant) -> list[dict[str, Any]]:
    """The Activity event entity's events, in order, with their attributes."""
    seen: list[dict[str, Any]] = []

    @callback
    def _changed(event: Event[Any]) -> None:
        new = event.data["new_state"]
        if event.data["entity_id"] == ACTIVITY and new is not None and new.attributes["event_type"]:
            seen.append(dict(new.attributes))

    hass.bus.async_listen("state_changed", _changed)
    return seen


async def test_the_calendar_lists_feeds_sleeps_baths_and_medicines_but_not_diapers(
    hass: HomeAssistant, server: FakeServer, mock_config_entry: MockConfigEntry
) -> None:
    server.add_record(DEVICE_A, "Formula", _id(1), when=_before(hours=6), amount=volume(4))
    server.add_record(
        DEVICE_A, "Nursing", _id(2), when=_before(hours=5), leftDuration=10, rightDuration=5
    )
    server.add_record(DEVICE_A, "Sleep", _id(3), when=_before(hours=4), duration=90)
    server.add_record(DEVICE_A, "Bath", _id(4), when=_before(hours=2), note="Bubbles")
    server.add_record(
        DEVICE_A,
        "Medication",
        _id(5),
        when=_before(hours=1),
        amount=2.5,
        medicationSelection={"name": "Tylenol", "unit": "ml", "objectID": _id(50)},
    )
    server.add_record(DEVICE_A, "Diaper", _id(6), when=_before(minutes=30), status=DIAPER_WET)
    await setup_integration(hass, mock_config_entry)

    events = await _events(hass, _before(hours=12), NOW + timedelta(hours=1))

    assert [event["summary"] for event in events] == [
        "Formula 4 oz",
        "Nursing (15 min)",
        "Sleep (1h 30m)",
        "Bath",
        "Medicine: Tylenol 2.5 ml",
    ]
    sleep = events[2]
    assert datetime.fromisoformat(sleep["end"]) - datetime.fromisoformat(
        sleep["start"]
    ) == timedelta(minutes=90)
    assert events[3]["description"] == "Bubbles"


async def test_only_events_in_the_asked_range_are_listed_and_a_sleep_running_into_it_counts(
    hass: HomeAssistant, server: FakeServer, mock_config_entry: MockConfigEntry
) -> None:
    server.add_record(DEVICE_A, "Formula", _id(1), when=_before(hours=6), amount=volume(4))
    server.add_record(DEVICE_A, "Sleep", _id(2), when=_before(hours=3), duration=120)
    await setup_integration(hass, mock_config_entry)

    events = await _events(hass, _before(hours=2), NOW)

    assert [event["summary"] for event in events] == ["Sleep (2h 0m)"]


async def test_a_running_sleep_lasts_until_now_and_is_the_calendars_current_event(
    hass: HomeAssistant, server: FakeServer, mock_config_entry: MockConfigEntry
) -> None:
    server.add_record(DEVICE_A, "Formula", _id(1), when=_before(hours=3), amount=volume(4))
    server.add_record(DEVICE_A, "Sleep", _id(2), when=_before(hours=1), duration=0)
    await setup_integration(hass, mock_config_entry)

    state = _state(hass, CALENDAR)
    assert state.state == "on"
    assert state.attributes["message"] == "Sleep (in progress)"

    events = await _events(hass, _before(hours=2), NOW + timedelta(hours=1))
    assert events[-1]["summary"] == "Sleep (in progress)"
    assert datetime.fromisoformat(events[-1]["end"]) == NOW + timedelta(minutes=15)


async def test_the_calendar_is_off_after_a_feeds_fifteen_minutes(
    hass: HomeAssistant, server: FakeServer, mock_config_entry: MockConfigEntry
) -> None:
    server.add_record(DEVICE_A, "Formula", _id(1), when=_before(minutes=40), amount=volume(4))
    await setup_integration(hass, mock_config_entry)

    state = _state(hass, CALENDAR)
    assert state.state == "off"
    assert state.attributes["message"] == "Formula 4 oz"


async def test_what_was_there_at_start_up_fires_nothing(
    hass: HomeAssistant,
    server: FakeServer,
    mock_config_entry: MockConfigEntry,
    fired: list[dict[str, Any]],
) -> None:
    server.add_record(DEVICE_A, "Diaper", _id(1), when=_before(minutes=10), status=DIAPER_WET)
    await setup_integration(hass, mock_config_entry)
    await tick(hass)

    assert fired == []
    assert _state(hass, ACTIVITY).state == "unknown"


async def test_a_new_diaper_and_feed_fire_their_events_with_details(
    hass: HomeAssistant,
    server: FakeServer,
    mock_config_entry: MockConfigEntry,
    fired: list[dict[str, Any]],
) -> None:
    await setup_integration(hass, mock_config_entry)

    server.add_record(DEVICE_A, "Diaper", _id(1), when=_before(minutes=2), status=DIAPER_MIXED)
    server.add_record(DEVICE_A, "Formula", _id(2), when=_before(minutes=1), amount=volume(3))
    await tick(hass)

    assert [event["event_type"] for event in fired] == ["diaper", "feeding"]
    diaper, feed = fired
    assert diaper["status"] == "mixed"
    assert diaper["object_id"] == _id(1)
    assert diaper["baby_name"] == BABY_ONE["name"]
    assert (feed["type"], feed["summary"]) == ("formula", "Formula 3 oz")


async def test_a_sleep_fires_when_it_starts_and_when_it_ends(
    hass: HomeAssistant,
    server: FakeServer,
    mock_config_entry: MockConfigEntry,
    fired: list[dict[str, Any]],
) -> None:
    await setup_integration(hass, mock_config_entry)

    server.add_record(DEVICE_A, "Sleep", _id(1), when=_before(minutes=1), duration=0)
    await tick(hass)
    server.add_record(DEVICE_A, "Sleep", _id(1), when=_before(minutes=1), duration=6, op=OP_UPDATE)
    await tick(hass)

    assert [(e["event_type"], e["is_sleeping"]) for e in fired] == [
        ("sleep_start", True),
        ("sleep_end", False),
    ]
    assert fired[-1]["duration"] == 6


async def test_a_deleted_record_fires_undo(
    hass: HomeAssistant,
    server: FakeServer,
    mock_config_entry: MockConfigEntry,
    fired: list[dict[str, Any]],
) -> None:
    server.add_record(DEVICE_A, "Diaper", _id(1), when=_before(hours=1), status=DIAPER_WET)
    await setup_integration(hass, mock_config_entry)

    server.add_record(
        DEVICE_A, "Diaper", _id(1), when=_before(hours=1), status=DIAPER_WET, op=OP_DELETE
    )
    await tick(hass)

    assert [(e["event_type"], e["object_id"], e["kind"]) for e in fired] == [
        ("undo", _id(1), "diaper")
    ]


async def test_an_old_record_uploaded_late_fires_nothing(
    hass: HomeAssistant,
    server: FakeServer,
    mock_config_entry: MockConfigEntry,
    fired: list[dict[str, Any]],
) -> None:
    await setup_integration(hass, mock_config_entry)

    server.add_record(DEVICE_A, "Diaper", _id(1), when=_before(days=3), status=DIAPER_WET)
    server.add_record(
        DEVICE_A, "Joy", _id(2), when=_before(days=3), pictureNote=_picture_note("OLD-1")
    )
    await tick(hass)

    assert fired == []


async def test_a_photo_added_to_a_record_fires_photo_and_becomes_the_latest_photo(
    hass: HomeAssistant,
    server: FakeServer,
    mock_config_entry: MockConfigEntry,
    fired: list[dict[str, Any]],
) -> None:
    server.pictures["PIC-1.jpg"] = JPEG
    server.add_record(DEVICE_A, "Joy", _id(1), when=_before(hours=2), note="First smile")
    await setup_integration(hass, mock_config_entry)
    assert _state(hass, LATEST_PHOTO).state == "unknown"

    server.add_record(
        DEVICE_A,
        "Joy",
        _id(1),
        when=_before(hours=2),
        note="First smile",
        pictureNote=_picture_note("PIC-1"),
        op=OP_UPDATE,
    )
    await tick(hass)

    assert [(e["event_type"], e["picture_id"], e["kind"]) for e in fired] == [
        ("photo", "PIC-1", None)
    ]
    state = _state(hass, LATEST_PHOTO)
    assert state.state != "unknown"
    assert state.attributes["picture_id"] == "PIC-1"
    assert state.attributes["object_type"] == "Joy"
    assert state.attributes["note"] == "First smile"
    assert [p["picture_id"] for p in state.attributes["recent"]] == ["PIC-1"]
    assert (await async_get_image(hass, LATEST_PHOTO)).content == JPEG


async def test_the_latest_photo_is_the_newest_records_photo_and_videos_are_left_out(
    hass: HomeAssistant, server: FakeServer, mock_config_entry: MockConfigEntry
) -> None:
    server.add_record(
        DEVICE_A, "Joy", _id(1), when=_before(hours=5), pictureNote=_picture_note("OLDER")
    )
    server.add_record(
        DEVICE_A, "Bath", _id(2), when=_before(hours=3), pictureNote=_picture_note("BATH")
    )
    server.add_record(
        DEVICE_A,
        "Joy",
        _id(3),
        when=_before(hours=1),
        pictureNote=_picture_note("VIDEO", media=MEDIA_VIDEO),
    )
    await setup_integration(hass, mock_config_entry)

    attributes = _state(hass, LATEST_PHOTO).attributes
    assert (attributes["picture_id"], attributes["kind"]) == ("BATH", "bath")
    assert [p["picture_id"] for p in attributes["recent"]] == ["BATH", "OLDER"]


async def test_the_landscape_photo_is_the_photos_landscape_crop(
    hass: HomeAssistant, server: FakeServer, mock_config_entry: MockConfigEntry
) -> None:
    server.add_payload(DEVICE_A, {**BABY_ONE, "pictureName": "PHOTO-1"})
    server.pictures["PHOTO-1_l.jpg"] = JPEG
    await setup_integration(hass, mock_config_entry)

    assert (await async_get_image(hass, LANDSCAPE)).content == JPEG
    assert server.picture_requests == ["PHOTO-1_l.jpg"]
    assert _state(hass, "image.baby_two_photo_landscape").state == "unknown"
