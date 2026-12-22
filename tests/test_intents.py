"""Fork: the Assist intents and the sentence file 1.x installed (intent.py, sentences.py)."""

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import intent
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pybabytracker import Diaper, Formula, Pumped, Sleep, Temperature
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.baby_tracker.const import DOMAIN
from custom_components.baby_tracker.intent import async_setup_intents, duration
from custom_components.baby_tracker.sentences import (
    FILE_NAME,
    ISSUE_CUSTOM_SENTENCES,
    TEMPLATE_DIR,
    baby_values,
    render,
)

from . import NOW, setup_integration
from .factories import DEVICE_A, volume
from .fake_server import FakeServer
from .helpers import posted

FEED_ID = "C3000000-0000-4000-8000-000000000001"


@pytest.fixture(autouse=True)
def _start_at_now(freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to(NOW)


@pytest.fixture(autouse=True)
def _own_config_folder(hass: HomeAssistant, tmp_path: Path) -> None:
    """Keep the sentence file out of the shared test config folder."""
    hass.config.config_dir = str(tmp_path)


async def _say(hass: HomeAssistant, intent_type: str, **slots: Any) -> intent.IntentResponse:
    await async_setup_intents(hass)
    return await intent.async_handle(
        hass, "test", intent_type, {name: {"value": value} for name, value in slots.items()}
    )


def _speech(response: intent.IntentResponse) -> str:
    return str(response.speech["plain"]["speech"])


def _records(server: FakeServer) -> list[Any]:
    return [record for _, _, record in posted(server)]


def test_durations_read_naturally() -> None:
    assert duration(0) == "less than a minute"
    assert duration(1) == "1 minute"
    assert duration(120) == "2 hours"
    assert duration(135) == "2 h 15 min"
    assert duration(27 * 60) == "1 day 3 h"


async def test_a_diaper_said_aloud_is_logged_for_the_baby_named(
    hass: HomeAssistant, init_integration: MockConfigEntry, server: FakeServer
) -> None:
    response = await _say(hass, "BabyTrackerLogDiaper", baby="baby one", kind="poopy")

    assert _speech(response) == "Logged a dirty diaper for Baby One."
    [diaper] = _records(server)
    assert isinstance(diaper, Diaper)
    assert diaper.note == "Added by voice"


async def test_with_two_babies_and_no_name_it_asks_which(
    hass: HomeAssistant, init_integration: MockConfigEntry, server: FakeServer
) -> None:
    response = await _say(hass, "BabyTrackerLogDiaper", kind="wet")

    assert response.response_type is intent.IntentResponseType.ERROR
    assert _speech(response) == "Which baby? Baby One or Baby Two."
    assert posted(server) == []


async def test_an_unknown_baby_is_said_so(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    response = await _say(hass, "BabyTrackerLogDiaper", baby="Zed", kind="wet")

    assert _speech(response) == "I don't know a baby called Zed."


async def test_a_bottle_takes_the_unit_said_and_the_type_said(
    hass: HomeAssistant, init_integration: MockConfigEntry, server: FakeServer
) -> None:
    first = await _say(hass, "BabyTrackerLogBottle", baby="Baby One", amount=4, unit="oz")
    second = await _say(
        hass, "BabyTrackerLogBottle", baby="Baby One", amount=90, unit="ml", type="breast milk"
    )

    assert _speech(first) == "Logged a 4 oz formula bottle for Baby One."
    assert _speech(second) == "Logged a 90 ml bottle of pumped milk for Baby One."
    formula, pumped = _records(server)
    assert isinstance(formula, Formula)
    assert isinstance(pumped, Pumped)


async def test_a_bottle_too_big_to_be_real_is_not_logged(
    hass: HomeAssistant, init_integration: MockConfigEntry, server: FakeServer
) -> None:
    response = await _say(hass, "BabyTrackerLogBottle", baby="Baby One", amount=400, unit="oz")

    assert "doesn't sound like a bottle" in _speech(response)
    assert posted(server) == []


async def test_sleep_starts_and_ends_by_voice(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    server: FakeServer,
    freezer: FrozenDateTimeFactory,
) -> None:
    started = await _say(hass, "BabyTrackerStartSleep", baby="Baby One")
    again = await _say(hass, "BabyTrackerStartSleep", baby="Baby One")
    freezer.tick(timedelta(minutes=45))
    ended = await _say(hass, "BabyTrackerEndSleep", baby="Baby One")

    assert _speech(started) == "Logged that Baby One fell asleep."
    assert _speech(again) == "Baby One is already asleep."
    assert _speech(ended) == "Logged that Baby One woke up after 45 minutes."
    assert isinstance(_records(server)[0], Sleep)


async def test_a_temperature_is_read_as_fahrenheit_or_celsius_by_its_number(
    hass: HomeAssistant, init_integration: MockConfigEntry, server: FakeServer
) -> None:
    fahrenheit = await _say(hass, "BabyTrackerLogTemperature", baby="Baby One", temperature=99.1)
    celsius = await _say(hass, "BabyTrackerLogTemperature", baby="Baby One", temperature=37.2)

    assert _speech(fahrenheit).endswith("99.1 degrees Fahrenheit for Baby One.")
    assert _speech(celsius).endswith("37.2 degrees Celsius for Baby One.")
    assert all(isinstance(record, Temperature) for record in _records(server))


async def test_last_feed_and_next_feed_are_answered(
    hass: HomeAssistant, server: FakeServer, mock_config_entry: MockConfigEntry
) -> None:
    server.add_record(DEVICE_A, "Formula", FEED_ID, when=NOW - timedelta(hours=1), amount=volume(4))
    await setup_integration(hass, mock_config_entry)

    last = await _say(hass, "BabyTrackerLastFeed", baby="Baby One")
    upcoming = await _say(hass, "BabyTrackerNextFeed", baby="Baby One")

    # The tests' home is metric.
    assert _speech(last) == "Baby One last ate 1 hour ago, a 118 ml bottle."
    assert _speech(upcoming).startswith("Baby One's next feed is expected around ")


async def test_a_question_about_an_untracked_activity_says_so(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    # The fixture's babies have diapers but no sleep.
    response = await _say(hass, "BabyTrackerSleepStatus", baby="Baby One")

    assert _speech(response) == "I haven't seen any sleep logged for Baby One lately."


async def test_the_summary_without_a_name_covers_every_baby(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    response = await _say(hass, "BabyTrackerSummary")

    assert _speech(response) == (
        "Baby One's last diaper was wet, 1 day 3 h ago. "
        "Baby Two's last diaper was dirty, 1 day 2 h ago."
    )


# --- the sentence file -----------------------------------------------------------------------


def test_the_template_parses_and_names_every_intent() -> None:
    from custom_components.baby_tracker.intent import HANDLERS

    template = yaml.safe_load((TEMPLATE_DIR / "en" / FILE_NAME).read_text(encoding="utf-8"))

    assert set(template["intents"]) == {handler.intent_type for handler in HANDLERS}


def test_names_with_template_syntax_are_matched_without_it() -> None:
    assert baby_values(["Ava", "Max (Jr)", None, ""]) == [
        "Ava",
        {"in": "Max Jr", "out": "Max (Jr)"},
    ]
    # Two names spoken the same way are one entry.
    assert len(baby_values(["Ava", " ava "])) == 1


def test_the_rendered_file_lists_the_babies() -> None:
    template = (TEMPLATE_DIR / "en" / FILE_NAME).read_text(encoding="utf-8")

    rendered = yaml.safe_load(render(template, ["Baby Two", "Baby One"]))

    assert rendered["lists"]["baby"]["values"] == ["Baby One", "Baby Two"]


async def test_a_repair_offers_to_write_the_sentences_and_writing_clears_it(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    await hass.async_block_till_done(wait_background_tasks=True)
    issue = ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_CUSTOM_SENTENCES)
    assert issue is not None
    assert issue.is_fixable
    assert issue.translation_placeholders is not None
    assert issue.translation_placeholders["baby"] == "Baby One"

    assert await async_setup_component(hass, "repairs", {})
    manager = hass.data["repairs"]["flow_manager"]
    result = await manager.async_init(DOMAIN, data={"issue_id": ISSUE_CUSTOM_SENTENCES})
    assert result["step_id"] == "confirm"
    result = await manager.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    written = Path(hass.config.path("custom_sentences", "en", FILE_NAME))
    text = await hass.async_add_executor_job(written.read_text, "utf-8")
    assert yaml.safe_load(text)["lists"]["baby"]["values"] == [
        "Baby One",
        "Baby Two",
    ]
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_CUSTOM_SENTENCES) is None
