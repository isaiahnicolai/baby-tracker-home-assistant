"""Fork: one Activity event entity per baby, as Baby Tracker 1.x had."""

from __future__ import annotations

from typing import override

from homeassistant.components.event import EventEntity, EventEntityDescription
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .activity_log import ACTIVITY_EVENT_TYPES, Seen, activity_changes, snapshot
from .coordinator import BabyTrackerConfigEntry, BabyTrackerCoordinator
from .entity import BabyTrackerBabyEntity
from .fork_platform import add_per_baby

PARALLEL_UPDATES = 0

ACTIVITY = EventEntityDescription(
    key="activity", translation_key="activity", event_types=ACTIVITY_EVENT_TYPES
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BabyTrackerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add an Activity event entity for every baby, and for babies that appear in later syncs."""
    coordinator = entry.runtime_data
    add_per_baby(
        entry,
        async_add_entities,
        lambda baby_id: [BabyTrackerActivityEvent(coordinator, baby_id)],
    )


class BabyTrackerActivityEvent(BabyTrackerBabyEntity, EventEntity):
    """Fires when a refresh brings something new for the baby.

    A feed, a diaper, the start or end of a sleep, a bath, a medicine, a photo, or a record that
    was deleted (``undo``). Its attributes carry the record's details, so automations can trigger
    on the event type without polling. What was there when Home Assistant started fires nothing.
    """

    def __init__(self, coordinator: BabyTrackerCoordinator, baby_id: str) -> None:
        """Set up the Activity event entity for one baby, remembering the records there now."""
        super().__init__(coordinator, ACTIVITY, baby_id)
        self._seen: dict[str, Seen] = snapshot(coordinator.engine.records.values(), baby_id)

    @callback
    @override
    def _handle_coordinator_update(self) -> None:
        self._seen, fired = activity_changes(
            self._seen,
            self.coordinator.engine.records.values(),
            self._baby_id,
            dt_util.utcnow(),
        )
        name = self._baby.name if self._baby is not None else None
        for event_type, details in fired:
            self._trigger_event(
                event_type, {"baby_id": self._baby_id, "baby_name": name, **details}
            )
            self.async_write_ha_state()
        if not fired:
            super()._handle_coordinator_update()
