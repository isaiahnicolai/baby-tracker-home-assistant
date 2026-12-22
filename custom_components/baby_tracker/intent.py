"""Fork: the Assist (voice) intents Baby Tracker 1.x had.

Log a diaper, bottle, sleep, nursing session or temperature, and ask when a baby last ate, what
their next feed is, how much they've had, and whether they're asleep. Home Assistant's intent
integration calls ``async_setup_intents`` for every integration that has this file. The sentences
that trigger the intents are in custom_sentences/; sentences.py says how they reach the config
directory. The writes are the ones the actions use.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, override

import probatio
from homeassistant.const import UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import intent
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import VolumeConverter
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM
from pybabytracker import (
    DIAPER_DIRTY,
    DIAPER_MIXED,
    DIAPER_WET,
    Diaper,
    Formula,
    Nursing,
    OtherFeed,
    Pumped,
    Sleep,
)

from .bottle import MILLILITERS, OUNCES, configured_bottle
from .const import DOMAIN
from .coordinator import BabyData, BabyTrackerCoordinator
from .helpers import volume_parts
from .predictions import BabyInsights
from .tracking import tracked_groups
from .writes import (
    async_log_bottle,
    async_log_diaper,
    async_log_temperature,
    async_start_nursing,
    async_start_sleep,
    async_stop_nursing,
    async_stop_sleep,
)

_LOGGER = logging.getLogger(__name__)

VOICE_NOTE = "Added by voice"

# What a diaper kind said aloud means.
DIAPER_KINDS = {"wet": "wet", "dirty": "dirty", "poopy": "dirty", "mixed": "mixed"}
DIAPER_WORDS = {DIAPER_WET: "wet", DIAPER_DIRTY: "dirty", DIAPER_MIXED: "mixed"}
BOTTLE_TYPES = ("formula", "pumped", "breast milk")
# A bottle larger than this is more likely a misheard number than a feed.
MAX_BOTTLE_ML = 1200
MAX_BOTTLE_OZ = 40
# Body temperatures, which tell Fahrenheit and Celsius apart whatever Home Assistant's units are.
FAHRENHEIT_RANGE = (90.0, 110.0)
CELSIUS_RANGE = (34.0, 43.0)
GROUP_WORDS = {"feeds": "feeds", "diapers": "diaper changes", "sleep": "sleep"}  # "any ..."


class Spoken(Exception):
    """Something to say instead of doing what was asked (a missing baby, a number too big)."""


# --- speech ----------------------------------------------------------------------------------


def english_join(names: list[str], conjunction: str = "and") -> str:
    """Join names as a sentence does: "A", "A and B", "A, B, and C"."""
    if len(names) <= 2:
        return f" {conjunction} ".join(names)
    return ", ".join(names[:-1]) + f", {conjunction} " + names[-1]


def number(value: float) -> str:
    """Return 120.0 as "120" and 4.5 as "4.5"."""
    return f"{value:g}"


def duration(minutes: float) -> str:
    """Return a span of time: "45 minutes", "2 hours", "2 h 15 min", "1 day 3 h"."""
    whole = max(0, int(minutes))
    if whole < 1:
        return "less than a minute"
    if whole < 60:
        return f"{whole} minute{'s' if whole != 1 else ''}"
    hours, rest = divmod(whole, 60)
    if hours < 24:
        return f"{hours} hour{'s' if hours != 1 else ''}" if not rest else f"{hours} h {rest} min"
    days, hours = divmod(hours, 24)
    day = f"{days} day{'s' if days != 1 else ''}"
    return day if not hours else f"{day} {hours} h"


def minutes_between(start: datetime, end: datetime) -> float:
    """Return the minutes from start to end."""
    return (end - start).total_seconds() // 60


def ago(moment: datetime, now: datetime) -> str:
    """Return how long before now a moment was: "45 minutes ago", "just now"."""
    minutes = minutes_between(moment, now)
    return "just now" if minutes < 1 else f"{duration(minutes)} ago"


def clock(moment: datetime) -> str:
    """Return the time of day in Home Assistant's time zone, "4:30 PM"."""
    return dt_util.as_local(moment).strftime("%I:%M %p").lstrip("0")


def uses_ounces(hass: HomeAssistant) -> bool:
    """Return whether Home Assistant's units are US customary."""
    return hass.config.units is US_CUSTOMARY_SYSTEM


def volume(hass: HomeAssistant, ml: float, *, with_unit: bool = True) -> str:
    """Return a volume in Home Assistant's unit: "118 ml" or "4 oz"."""
    if uses_ounces(hass):
        oz = VolumeConverter.convert(ml, UnitOfVolume.MILLILITERS, UnitOfVolume.FLUID_OUNCES)
        text, unit = number(round(oz, 1)), "oz"
    else:
        text, unit = number(round(ml)), "ml"
    return f"{text} {unit}" if with_unit else text


def _record_volume_ml(record: Formula | Pumped) -> float | None:
    value, unit = volume_parts(record.volume)
    if value is None:
        return None
    if unit == OUNCES:
        return VolumeConverter.convert(value, UnitOfVolume.FLUID_OUNCES, UnitOfVolume.MILLILITERS)
    return value


@dataclass(frozen=True)
class Asked:
    """The baby a request is about, and what's known of them."""

    coordinator: BabyTrackerCoordinator
    baby: BabyData
    insights: BabyInsights | None
    tracked: frozenset[str]

    @property
    def name(self) -> str:
        """Return the baby's name."""
        return self.baby.name or "the baby"


def last_feed_speech(hass: HomeAssistant, asked: Asked, now: datetime) -> str | None:
    """Say when the baby last ate, and what."""
    feed = asked.baby.feed
    if feed is None or feed.time is None:
        return None
    what = ""
    if isinstance(feed, Nursing):
        minutes = sum(
            part or 0 for part in (feed.left_duration, feed.right_duration, feed.both_duration)
        )
        what = f", nursing for {duration(minutes)}" if minutes else ", nursing"
    elif isinstance(feed, Formula | Pumped):
        ml = _record_volume_ml(feed)
        bottle = f"a {volume(hass, ml)} bottle" if ml is not None else "a bottle"
        what = ", " + bottle + (" of pumped milk" if isinstance(feed, Pumped) else "")
    elif isinstance(feed, OtherFeed) and feed.food_name:
        what = f", {feed.food_name.lower()}"
    return f"{asked.name} last ate {ago(feed.time, now)}{what}."


def last_diaper_speech(asked: Asked, now: datetime) -> str | None:
    """Say when the baby's diaper was last changed, and what it was."""
    diaper = asked.baby.diaper
    if diaper is None or diaper.time is None:
        return None
    kind = (
        DIAPER_WORDS.get(diaper.status)
        if isinstance(diaper, Diaper) and diaper.status is not None
        else None
    )
    if kind:
        return f"{asked.name}'s last diaper was {kind}, {ago(diaper.time, now)}."
    return f"{asked.name}'s last diaper was {ago(diaper.time, now)}."


def next_feed_speech(asked: Asked, now: datetime) -> str | None:
    """Say when the baby's next feed is expected."""
    feed = asked.insights.next_feed if asked.insights else None
    if feed is None or feed.predicted_at is None:
        return None
    moment = feed.predicted_at
    if moment - now > timedelta(minutes=1):
        return (
            f"{asked.name}'s next feed is expected around {clock(moment)}, "
            f"in {duration(minutes_between(now, moment))}."
        )
    return f"{asked.name} is due for a feed. It was expected around {clock(moment)}."


def next_sleep_speech(asked: Asked, now: datetime) -> str | None:
    """Say when the baby should nap next, or when a sleeping baby should wake."""
    sleep = asked.insights.next_sleep if asked.insights else None
    if sleep is None:
        return None
    name = asked.name
    if sleep.is_asleep:
        wake = sleep.expected_wake_at
        if wake is None:
            return None
        since = sleep.asleep_since
        lead = (
            f"{name} has been asleep for {duration(minutes_between(since, now))}"
            if since
            else f"{name} is asleep"
        )
        if wake - now > timedelta(minutes=1):
            return f"{lead} and is expected to wake around {clock(wake)}."
        return f"{lead} and was expected to wake around {clock(wake)}."
    moment = sleep.next_sleep_at
    if moment is None:
        return None
    awake = sleep.awake_since
    lead = (
        f"{name} has been awake for {duration(minutes_between(awake, now))}; "
        if awake
        else f"{name} is awake; "
    )
    if moment - now > timedelta(minutes=1):
        return (
            f"{lead}the next nap is expected around {clock(moment)}, "
            f"in {duration(minutes_between(now, moment))}."
        )
    return f"{lead}a nap is due. It was expected around {clock(moment)}."


def intake_speech(hass: HomeAssistant, asked: Asked) -> str | None:
    """Say how much the baby has had in the last 24 hours, and whether that's enough."""
    intake = asked.insights.intake if asked.insights else None
    if intake is None:
        return None
    speech = f"{asked.name} has had {volume(hass, intake.actual_ml)} in the last 24 hours"
    if intake.status in ("low", "high"):
        speech += f", which is {intake.status}"
    elif intake.status == "ok":
        speech += ", which is within the expected range"
    speech += "."
    low, high = intake.expected_min_ml, intake.expected_max_ml
    if low and high and intake.status in ("low", "high", "ok"):
        unit = "oz" if uses_ounces(hass) else "ml"
        speech += (
            f" Expected is {volume(hass, low, with_unit=False)} to "
            f"{volume(hass, high, with_unit=False)} {unit}."
        )
    return speech


def sleep_speech(asked: Asked, now: datetime) -> str | None:
    """Say whether the baby is asleep or awake, and for how long."""
    running = asked.baby.running_sleep
    if running is not None and running.time is not None:
        minutes = minutes_between(running.time, now)
        return f"{asked.name} has been asleep for {duration(minutes)}, since {clock(running.time)}."
    sleep = asked.baby.sleep
    if not isinstance(sleep, Sleep) or sleep.time is None:
        return None
    slept = sleep.duration or 0
    woke = sleep.time + timedelta(minutes=slept)
    speech = f"{asked.name} has been awake for {duration(minutes_between(woke, now))}."
    return speech + (f" The last sleep lasted {duration(slept)}." if slept else "")


def summary_speech(hass: HomeAssistant, asked: Asked, now: datetime) -> str:
    """Give a short status: last feed, last diaper, sleep and next feed."""
    tracked = asked.tracked
    parts = (
        last_feed_speech(hass, asked, now) if "feeds" in tracked else None,
        last_diaper_speech(asked, now) if "diapers" in tracked else None,
        sleep_speech(asked, now) if "sleep" in tracked else None,
        next_feed_speech(asked, now) if "feeds" in tracked else None,
    )
    return " ".join(part for part in parts if part) or (
        f"I don't have anything logged for {asked.name} yet."
    )


# --- handlers --------------------------------------------------------------------------------


def _coordinators(hass: HomeAssistant) -> list[BabyTrackerCoordinator]:
    return [entry.runtime_data for entry in hass.config_entries.async_loaded_entries(DOMAIN)]


def _asked(coordinator: BabyTrackerCoordinator, baby: BabyData) -> Asked:
    extras = coordinator.data.extras.get(baby.baby_id)
    tracked, _ = tracked_groups(coordinator.config_entry.options, baby, extras, dt_util.utcnow())
    return Asked(coordinator, baby, extras.insights if extras else None, tracked)


def all_babies(hass: HomeAssistant) -> list[Asked]:
    """Return every loaded account's babies."""
    return [
        _asked(coordinator, baby)
        for coordinator in _coordinators(hass)
        for baby in coordinator.data.babies.values()
    ]


BABY = {probatio.Optional("baby"): cv.string}


class BabyIntent(intent.IntentHandler):
    """Base for the intents.

    A subclass sets the slots and does its work in ``async_answer``, which returns the speech. It
    raises ``Spoken`` to say something else instead; a failed write is spoken too.
    """

    #: For a question: the activity group it's about, which must be tracked for the baby.
    group: str | None = None
    description: str

    @override
    async def async_handle(self, intent_obj: intent.Intent) -> intent.IntentResponse:
        """Answer the request."""
        response = intent_obj.create_response()
        try:
            slots = self.async_validate_slots(intent_obj.slots)
            speech = await self.async_answer(intent_obj.hass, slots)
        except probatio.Invalid as err:
            _LOGGER.warning("Invalid slots for %s: %s", self.intent_type, err)
            response.async_set_error(
                intent.IntentResponseErrorCode.NO_VALID_TARGETS,
                "Sorry, I didn't understand that.",
            )
            return response
        except Spoken as err:
            response.async_set_error(intent.IntentResponseErrorCode.NO_VALID_TARGETS, str(err))
            return response
        except HomeAssistantError as err:
            _LOGGER.warning("Could not handle %s: %s", self.intent_type, err)
            response.async_set_error(
                intent.IntentResponseErrorCode.FAILED_TO_HANDLE,
                "Sorry, I couldn't do that in Baby Tracker.",
            )
            return response
        response.async_set_speech(speech)
        return response

    async def async_answer(self, hass: HomeAssistant, slots: dict[str, Any]) -> str:
        """Do the work and return what to say."""
        raise NotImplementedError

    @staticmethod
    def named(slots: dict[str, Any]) -> str | None:
        """Return the baby's name as spoken, if one was."""
        value = (slots.get("baby") or {}).get("value")
        return str(value) if value else None

    def baby(self, hass: HomeAssistant, slots: dict[str, Any]) -> Asked:
        """Return the baby named (any capitalisation), else the only baby.

        With several babies and no name, asks which one.
        """
        babies = all_babies(hass)
        if not babies:
            raise Spoken("There are no babies in Baby Tracker yet.")
        named = self.named(slots)
        if named:
            for asked in babies:
                if (asked.baby.name or "").strip().casefold() == named.strip().casefold():
                    return asked
            raise Spoken(f"I don't know a baby called {named}.")
        if len(babies) == 1:
            return babies[0]
        raise Spoken(f"Which baby? {english_join([b.name for b in babies], 'or')}.")

    def asked(self, hass: HomeAssistant, slots: dict[str, Any]) -> Asked:
        """Return the baby a question is about, saying so when its group isn't tracked."""
        asked = self.baby(hass, slots)
        if self.group and self.group not in asked.tracked:
            raise Spoken(
                f"I haven't seen any {GROUP_WORDS[self.group]} logged for {asked.name} lately."
            )
        return asked


class LogDiaperIntent(BabyIntent):
    """Log a diaper."""

    intent_type = "BabyTrackerLogDiaper"
    description = "Logs a diaper change (wet, dirty or mixed) for a baby in Baby Tracker"
    slot_schema = {**BABY, probatio.Required("kind"): probatio.In(list(DIAPER_KINDS))}

    @override
    async def async_answer(self, hass: HomeAssistant, slots: dict[str, Any]) -> str:
        """Log the diaper."""
        kind = DIAPER_KINDS[slots["kind"]["value"]]
        asked = self.baby(hass, slots)
        await async_log_diaper(asked.coordinator, asked.baby.baby_id, kind, note=VOICE_NOTE)
        return f"Logged a {kind} diaper for {asked.name}."


class LogBottleIntent(BabyIntent):
    """Log a bottle."""

    intent_type = "BabyTrackerLogBottle"
    description = "Logs a bottle of formula or pumped milk for a baby in Baby Tracker"
    slot_schema = {
        **BABY,
        probatio.Required("amount"): probatio.Coerce(float),
        probatio.Optional("unit"): probatio.In(["ml", "oz"]),
        probatio.Optional("type"): probatio.In(list(BOTTLE_TYPES)),
    }

    @override
    async def async_answer(self, hass: HomeAssistant, slots: dict[str, Any]) -> str:
        """Log the bottle, in the unit said or Home Assistant's."""
        amount = slots["amount"]["value"]
        unit = (slots.get("unit") or {}).get("value") or ("oz" if uses_ounces(hass) else "ml")
        said = (slots.get("type") or {}).get("value")
        asked = self.baby(hass, slots)
        if amount <= 0 or amount > (MAX_BOTTLE_OZ if unit == "oz" else MAX_BOTTLE_ML):
            raise Spoken(
                f"{number(amount)} {unit} doesn't sound like a bottle, so I haven't logged it."
            )
        if said is None:
            _, _, kind = configured_bottle(hass, asked.coordinator.config_entry.options)
        else:
            kind = "formula" if said == "formula" else "pumped"
        await async_log_bottle(
            asked.coordinator,
            asked.baby.baby_id,
            kind,
            amount,
            unit=OUNCES if unit == "oz" else MILLILITERS,
            note=VOICE_NOTE,
        )
        if kind == "pumped":
            return f"Logged a {number(amount)} {unit} bottle of pumped milk for {asked.name}."
        return f"Logged a {number(amount)} {unit} formula bottle for {asked.name}."


class StartSleepIntent(BabyIntent):
    """Start a sleep."""

    intent_type = "BabyTrackerStartSleep"
    description = "Logs that a baby has fallen asleep in Baby Tracker"
    slot_schema = BABY

    @override
    async def async_answer(self, hass: HomeAssistant, slots: dict[str, Any]) -> str:
        """Start the sleep, unless one is running."""
        asked = self.baby(hass, slots)
        if asked.baby.running_sleep is not None:
            return f"{asked.name} is already asleep."
        await async_start_sleep(asked.coordinator, asked.baby.baby_id, note=VOICE_NOTE)
        return f"Logged that {asked.name} fell asleep."


class EndSleepIntent(BabyIntent):
    """End the running sleep."""

    intent_type = "BabyTrackerEndSleep"
    description = "Logs that a baby has woken up in Baby Tracker"
    slot_schema = BABY

    @override
    async def async_answer(self, hass: HomeAssistant, slots: dict[str, Any]) -> str:
        """End the sleep, saying how long it was."""
        asked = self.baby(hass, slots)
        running = asked.baby.running_sleep
        if running is None:
            return f"{asked.name} isn't asleep, so there's no sleep to end."
        await async_stop_sleep(asked.coordinator, asked.baby.baby_id)
        slept = (
            f" after {duration(minutes_between(running.time, dt_util.utcnow()))}"
            if running.time
            else ""
        )
        return f"Logged that {asked.name} woke up{slept}."


class StartNursingIntent(BabyIntent):
    """Start or switch the nursing timer."""

    intent_type = "BabyTrackerStartNursing"
    description = "Starts timing a nursing session on the left or right side in Baby Tracker"
    slot_schema = {**BABY, probatio.Required("side"): probatio.In(["left", "right"])}

    @override
    async def async_answer(self, hass: HomeAssistant, slots: dict[str, Any]) -> str:
        """Start the timer on the side said."""
        side = slots["side"]["value"]
        asked = self.baby(hass, slots)
        await async_start_nursing(asked.coordinator, asked.baby.baby_id, side)
        return f"Started timing {asked.name} on the {side}."


class EndNursingIntent(BabyIntent):
    """Stop the nursing timer and log the session."""

    intent_type = "BabyTrackerEndNursing"
    description = "Ends a baby's running nursing session and logs it in Baby Tracker"
    slot_schema = BABY

    @override
    async def async_answer(self, hass: HomeAssistant, slots: dict[str, Any]) -> str:
        """Log the session."""
        asked = self.baby(hass, slots)
        if asked.baby.nursing is None:
            return f"No nursing session is running for {asked.name}."
        await async_stop_nursing(asked.coordinator, asked.baby.baby_id, note=VOICE_NOTE)
        return f"Logged {asked.name}'s nursing."


class LogTemperatureIntent(BabyIntent):
    """Log a temperature."""

    intent_type = "BabyTrackerLogTemperature"
    description = "Logs a baby's temperature in Baby Tracker"
    slot_schema = {**BABY, probatio.Required("temperature"): probatio.Coerce(float)}

    @override
    async def async_answer(self, hass: HomeAssistant, slots: dict[str, Any]) -> str:
        """Log it, telling Fahrenheit from Celsius by the number."""
        temperature = slots["temperature"]["value"]
        # 37.2 can only be Celsius and 98.6 only Fahrenheit.
        if FAHRENHEIT_RANGE[0] <= temperature <= FAHRENHEIT_RANGE[1]:
            unit, word = "°F", "Fahrenheit"
        elif CELSIUS_RANGE[0] <= temperature <= CELSIUS_RANGE[1]:
            unit, word = "°C", "Celsius"
        else:
            raise Spoken(
                f"{number(temperature)} degrees doesn't sound like a body temperature, "
                "so I haven't logged it."
            )
        asked = self.baby(hass, slots)
        await async_log_temperature(
            asked.coordinator, asked.baby.baby_id, temperature, unit=unit, note=VOICE_NOTE
        )
        return f"Logged a temperature of {number(temperature)} degrees {word} for {asked.name}."


class LastFeedIntent(BabyIntent):
    """When did the baby last eat."""

    group = "feeds"
    intent_type = "BabyTrackerLastFeed"
    description = "Says when a baby last ate and what it was"
    slot_schema = BABY

    @override
    async def async_answer(self, hass: HomeAssistant, slots: dict[str, Any]) -> str:
        """Answer."""
        asked = self.asked(hass, slots)
        return last_feed_speech(hass, asked, dt_util.utcnow()) or (
            f"I don't have any feeds logged for {asked.name}."
        )


class LastDiaperIntent(BabyIntent):
    """When was the last diaper."""

    group = "diapers"
    intent_type = "BabyTrackerLastDiaper"
    description = "Says when a baby's diaper was last changed and what it was"
    slot_schema = BABY

    @override
    async def async_answer(self, hass: HomeAssistant, slots: dict[str, Any]) -> str:
        """Answer."""
        asked = self.asked(hass, slots)
        return last_diaper_speech(asked, dt_util.utcnow()) or (
            f"I don't have any diaper changes logged for {asked.name}."
        )


class NextFeedIntent(BabyIntent):
    """When is the next feed."""

    group = "feeds"
    intent_type = "BabyTrackerNextFeed"
    description = "Says when a baby's next feed is expected"
    slot_schema = BABY

    @override
    async def async_answer(self, hass: HomeAssistant, slots: dict[str, Any]) -> str:
        """Answer."""
        asked = self.asked(hass, slots)
        return next_feed_speech(asked, dt_util.utcnow()) or (
            f"I don't have enough feeds logged to predict {asked.name}'s next feed yet."
        )


class NextSleepIntent(BabyIntent):
    """When is the next nap, or the wake."""

    group = "sleep"
    intent_type = "BabyTrackerNextSleep"
    description = "Says when a baby should nap next, or when a sleeping baby should wake"
    slot_schema = BABY

    @override
    async def async_answer(self, hass: HomeAssistant, slots: dict[str, Any]) -> str:
        """Answer."""
        asked = self.asked(hass, slots)
        return next_sleep_speech(asked, dt_util.utcnow()) or (
            f"I don't have enough sleep logged to predict {asked.name}'s next nap yet."
        )


class IntakeTodayIntent(BabyIntent):
    """How much has the baby had."""

    group = "feeds"
    intent_type = "BabyTrackerIntakeToday"
    description = "Says how much a baby has eaten in the last 24 hours and whether that's enough"
    slot_schema = BABY

    @override
    async def async_answer(self, hass: HomeAssistant, slots: dict[str, Any]) -> str:
        """Answer."""
        asked = self.asked(hass, slots)
        return intake_speech(hass, asked) or (
            f"I don't have enough feeds logged to say how much {asked.name} has had."
        )


class SleepStatusIntent(BabyIntent):
    """Is the baby asleep."""

    group = "sleep"
    intent_type = "BabyTrackerSleepStatus"
    description = "Says whether a baby is asleep or awake and for how long"
    slot_schema = BABY

    @override
    async def async_answer(self, hass: HomeAssistant, slots: dict[str, Any]) -> str:
        """Answer."""
        asked = self.asked(hass, slots)
        return sleep_speech(asked, dt_util.utcnow()) or (
            f"I don't have any sleep logged for {asked.name}."
        )


class SummaryIntent(BabyIntent):
    """How is the baby doing."""

    intent_type = "BabyTrackerSummary"
    description = "Gives a short status of a baby, or of every baby"
    slot_schema = BABY

    @override
    async def async_answer(self, hass: HomeAssistant, slots: dict[str, Any]) -> str:
        """Answer for the baby named, or for every baby when none is."""
        now = dt_util.utcnow()
        babies = all_babies(hass)
        # No baby named, and several: everyone.
        many = not self.named(slots) and len(babies) > 1
        chosen = babies if many else [self.baby(hass, slots)]
        return " ".join(summary_speech(hass, asked, now) for asked in chosen)


HANDLERS: tuple[type[BabyIntent], ...] = (
    LogDiaperIntent,
    LogBottleIntent,
    StartSleepIntent,
    EndSleepIntent,
    StartNursingIntent,
    EndNursingIntent,
    LogTemperatureIntent,
    LastFeedIntent,
    LastDiaperIntent,
    NextFeedIntent,
    IntakeTodayIntent,
    NextSleepIntent,
    SleepStatusIntent,
    SummaryIntent,
)


async def async_setup_intents(hass: HomeAssistant) -> None:
    """Register the intents (called by Home Assistant's intent integration)."""
    registered = {handler.intent_type for handler in intent.async_get(hass)}
    for handler in HANDLERS:
        if handler.intent_type not in registered:
            intent.async_register(hass, handler())
