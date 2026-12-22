"""Fork: record a baby's sleep from another Home Assistant entity (a Snoo, an Owlet, a bed sensor).

Ported from Baby Tracker 1.x. A sleep starts in Baby Tracker once the entity has shown an asleep
state for the minimum length, back-dated to when it went to sleep. It ends when the entity has
left the asleep states for longer than the gap, at the moment it left them; a shorter wake is the
same sleep. The state survives a restart.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Coroutine
from datetime import datetime, timedelta
from typing import Any

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_call_later, async_track_state_change_event
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey

from .const import DOMAIN, STORAGE_VERSION
from .coordinator import BabyTrackerCoordinator
from .fork_options import SleepSourceSettings, sleep_sources
from .writes import async_start_sleep, async_stop_sleep

_LOGGER = logging.getLogger(__name__)

# Each loaded entry's sleep sources, by entry ID.
DATA_SLEEP_SOURCES: HassKey[dict[str, SleepSourceManager]] = HassKey("baby_tracker_sleep_sources")


def sleep_source_manager(hass: HomeAssistant, entry_id: str) -> SleepSourceManager | None:
    """Return an entry's sleep sources, while it's loaded."""
    return hass.data.get(DATA_SLEEP_SOURCES, {}).get(entry_id)


async def async_start_sleep_sources(
    hass: HomeAssistant, coordinator: BabyTrackerCoordinator
) -> None:
    """Start following an entry's sleep sources, until the entry unloads."""
    entry = coordinator.config_entry
    manager = SleepSourceManager(hass, coordinator)
    await manager.async_start()
    managers = hass.data.setdefault(DATA_SLEEP_SOURCES, {})
    managers[entry.entry_id] = manager

    async def _async_stop() -> None:
        managers.pop(entry.entry_id, None)
        await manager.async_stop()

    entry.async_on_unload(_async_stop)


def sleep_source_storage_key(entry_id: str) -> str:
    """Return the storage key of an entry's sleep source state."""
    return f"{DOMAIN}.{entry_id}.sleep_source"


class SleepSource:
    """Follows one entity for one baby and logs its sleep.

    ``candidate_start``: when the entity last entered an asleep state (None: the baby is awake).
    ``logging``: the sleep's start has been written.
    ``pending_end``: when the entity left the asleep states, while the gap decides whether that
    is a real wake (None: still asleep).
    """

    def __init__(
        self, manager: SleepSourceManager, baby_id: str, settings: SleepSourceSettings
    ) -> None:
        """Set up the source."""
        self.manager = manager
        self.baby_id = baby_id
        self.entity_id = settings.entity_id
        self.asleep_states = settings.asleep_states
        self.gap = timedelta(minutes=settings.gap_minutes)
        self.minimum = timedelta(minutes=settings.min_minutes)
        self.candidate_start: datetime | None = None
        self.logging = False
        self.pending_end: datetime | None = None
        self._timers: dict[str, CALLBACK_TYPE] = {}
        self._lock = asyncio.Lock()

    @property
    def active(self) -> bool:
        """Return whether the baby counts as asleep through the source (a short wake included)."""
        return self.candidate_start is not None

    def status(self) -> dict[str, Any]:
        """Return what the Sleep source sensor shows."""
        return {
            "active": self.active,
            "source_entity": self.entity_id,
            "since": self.candidate_start.isoformat() if self.candidate_start else None,
            "pending_end": self.pending_end.isoformat() if self.pending_end else None,
        }

    def payload(self) -> dict[str, Any]:
        """Return what is saved across a restart."""
        return {
            "candidate_start": self.candidate_start.isoformat() if self.candidate_start else None,
            "logging": self.logging,
            "pending_end": self.pending_end.isoformat() if self.pending_end else None,
        }

    def restore(self, stored: dict[str, Any]) -> None:
        """Take back what was saved before a restart; anything unreadable is dropped."""
        start, end = stored.get("candidate_start"), stored.get("pending_end")
        self.candidate_start = dt_util.parse_datetime(start) if isinstance(start, str) else None
        self.pending_end = dt_util.parse_datetime(end) if isinstance(end, str) else None
        self.logging = bool(stored.get("logging"))
        if self.candidate_start is None:
            self.reset()

    def reset(self) -> None:
        """Forget the sleep being followed."""
        self.candidate_start = None
        self.pending_end = None
        self.logging = False

    def _cancel(self, name: str) -> None:
        if cancel := self._timers.pop(name, None):
            cancel()

    def cancel_timers(self) -> None:
        """Stop every timer."""
        for name in list(self._timers):
            self._cancel(name)

    def _schedule(
        self, name: str, due: datetime, handler: Callable[[], Coroutine[Any, Any, None]]
    ) -> None:
        self._cancel(name)
        delay = max(0.0, (due - dt_util.utcnow()).total_seconds())

        @callback
        def fire(_now: datetime) -> None:
            self._timers.pop(name, None)
            self.manager.hass.async_create_task(handler())

        self._timers[name] = async_call_later(self.manager.hass, delay, fire)

    def arm(self) -> None:
        """Start the timer the current state is waiting on."""
        if self.candidate_start is None:
            return
        if self.pending_end is not None:
            self._schedule("gap", self.pending_end + self.gap, self._async_gap_elapsed)
        elif not self.logging:
            self._schedule("min", self.candidate_start + self.minimum, self._async_min_elapsed)

    def evaluate(self, state: State | None, when: datetime) -> None:
        """Take the entity's state, as it was at ``when``, into the state machine."""
        if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return
        if state.state.lower() in self.asleep_states:
            if self.pending_end is not None:
                # Back to sleep inside the gap: the same sleep.
                self.pending_end = None
                self._cancel("gap")
                self.arm()
            elif self.candidate_start is None:
                self.candidate_start = when
                self.logging = False
                self.arm()
            else:
                return
        elif self.candidate_start is not None and self.pending_end is None:
            self.pending_end = when
            self._cancel("min")
            self.arm()
        else:
            return
        self.manager.changed()

    async def _async_min_elapsed(self) -> None:
        async with self._lock:
            if self.candidate_start is None or self.logging or self.pending_end is not None:
                return
            await self._async_start()

    async def _async_gap_elapsed(self) -> None:
        async with self._lock:
            if self.candidate_start is None or self.pending_end is None:
                return
            if not self.logging:
                if self.pending_end - self.candidate_start < self.minimum:
                    _LOGGER.debug("The sleep seen on %s was too short to log", self.entity_id)
                    self.reset()
                    self.manager.changed()
                    return
                if not await self._async_start():
                    return
            await self._async_end()

    def _note(self) -> str:
        state = self.manager.hass.states.get(self.entity_id)
        return f"From {state.name if state else self.entity_id}"

    def _already_sleeping(self) -> bool:
        baby = self.manager.coordinator.data.babies.get(self.baby_id)
        return baby is not None and baby.running_sleep is not None

    async def _async_start(self) -> bool:
        """Write the sleep's start, back-dated; return whether a sleep is now on record."""
        if self._already_sleeping():
            _LOGGER.info("A sleep is already running for %s; not starting another", self.baby_id)
            self.logging = True
            self.manager.changed()
            return True
        try:
            await async_start_sleep(
                self.manager.coordinator,
                self.baby_id,
                start=self.candidate_start,
                note=self._note(),
            )
        except HomeAssistantError as err:
            _LOGGER.warning("Couldn't log the sleep start from %s: %s", self.entity_id, err)
            return False
        self.logging = True
        self.manager.changed()
        return True

    async def _async_end(self) -> None:
        """Write the sleep's end at the moment the entity left the asleep states."""
        try:
            await async_stop_sleep(self.manager.coordinator, self.baby_id, end=self.pending_end)
        except HomeAssistantError as err:
            # Most likely there is no sleep to end (it was ended by hand).
            _LOGGER.info("Couldn't log the sleep end from %s: %s", self.entity_id, err)
        self.reset()
        self.manager.changed()


class SleepSourceManager:
    """The sleep sources of one config entry."""

    def __init__(self, hass: HomeAssistant, coordinator: BabyTrackerCoordinator) -> None:
        """Set up a source for each baby the options give one."""
        self.hass = hass
        self.coordinator = coordinator
        entry = coordinator.config_entry
        self.sources = {
            baby_id: SleepSource(self, baby_id, settings)
            for baby_id, settings in sleep_sources(entry.options).items()
        }
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, sleep_source_storage_key(entry.entry_id)
        )
        self._unsubscribe: CALLBACK_TYPE | None = None

    def status(self, baby_id: str) -> dict[str, Any] | None:
        """Return a baby's source status, or None without a source."""
        source = self.sources.get(baby_id)
        return source.status() if source is not None else None

    def changed(self) -> None:
        """Save the state, and let the entities update."""
        self._store.async_delay_save(self._payload, 0)
        self.coordinator.async_update_listeners()

    def _payload(self) -> dict[str, Any]:
        return {
            baby_id: source.payload() for baby_id, source in self.sources.items() if source.active
        }

    async def async_start(self) -> None:
        """Take back the saved state, check the entities as they are now, and start listening."""
        if not self.sources:
            return
        try:
            stored = await self._store.async_load() or {}
        except HomeAssistantError as err:
            _LOGGER.warning(
                "The saved sleep source state couldn't be read (%s); starting over", err
            )
            stored = {}
        now = dt_util.utcnow()
        for baby_id, source in self.sources.items():
            saved = stored.get(baby_id)
            if isinstance(saved, dict):
                source.restore(saved)
            # What happened while Home Assistant was down is only known from now on.
            source.evaluate(self.hass.states.get(source.entity_id), now)
            source.arm()
        entity_ids = [source.entity_id for source in self.sources.values()]
        if entity_ids:
            self._unsubscribe = async_track_state_change_event(
                self.hass, entity_ids, self._async_state_changed
            )

    @callback
    def _async_state_changed(self, event: Event[EventStateChangedData]) -> None:
        new_state = event.data["new_state"]
        if new_state is None:
            return
        for source in self.sources.values():
            if source.entity_id == event.data["entity_id"]:
                source.evaluate(new_state, new_state.last_changed)

    async def async_stop(self) -> None:
        """Stop listening and save the state now."""
        if self._unsubscribe:
            self._unsubscribe()
            self._unsubscribe = None
        for source in self.sources.values():
            source.cancel_timers()
        await self._store.async_save(self._payload())
