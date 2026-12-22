"""Fork: what happened for each baby, as a calendar, as Baby Tracker 1.x showed it."""

from __future__ import annotations

from datetime import datetime
from typing import override

from homeassistant.components.calendar import (
    CalendarEntity,
    CalendarEntityDescription,
    CalendarEvent,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .activity_log import LogEvent, events_between, log_event
from .coordinator import BabyTrackerConfigEntry, BabyTrackerCoordinator
from .entity import BabyTrackerBabyEntity
from .fork_platform import add_per_baby

PARALLEL_UPDATES = 0

CALENDAR = CalendarEntityDescription(key="activity_calendar", translation_key="activity_calendar")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BabyTrackerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a calendar for every baby, and for babies that appear in later syncs."""
    coordinator = entry.runtime_data
    add_per_baby(
        entry, async_add_entities, lambda baby_id: [BabyTrackerCalendar(coordinator, baby_id)]
    )


def _calendar_event(event: LogEvent) -> CalendarEvent:
    return CalendarEvent(
        start=dt_util.as_local(event.start),
        end=dt_util.as_local(event.end),
        summary=event.summary,
        description=event.description,
        uid=event.record_id,
    )


class BabyTrackerCalendar(BabyTrackerBabyEntity, CalendarEntity):
    """A baby's feeds, sleeps, baths, doctor visits and medicines.

    A sleep lasts as long as it did; everything else is a 15-minute event. The calendar's current
    event is the newest of them, so its state is on for the 15 minutes after a feed and while a
    sleep runs.
    """

    def __init__(self, coordinator: BabyTrackerCoordinator, baby_id: str) -> None:
        """Set up the calendar for one baby."""
        super().__init__(coordinator, CALENDAR, baby_id)

    @property
    @override
    def event(self) -> CalendarEvent | None:
        """Return the newest event, from the last refresh."""
        extras = self.coordinator.data.extras.get(self._baby_id)
        record = extras.last_event if extras is not None else None
        event = log_event(record, dt_util.utcnow()) if record is not None else None
        return _calendar_event(event) if event is not None else None

    @override
    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        """Return the baby's events between two times, from the records held in memory."""
        return [
            _calendar_event(event)
            for event in events_between(
                self.coordinator.engine.records.values(),
                self._baby_id,
                start_date,
                end_date,
                dt_util.utcnow(),
            )
        ]
