"""Baby Tracker."""

from homeassistant.config_entries import ConfigEntryState  # Core PR 6
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv  # Core PR 9
from homeassistant.helpers import device_registry as dr  # Core PR 6
from homeassistant.helpers import issue_registry as ir  # Fork
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType  # Core PR 9
from pybabytracker import BabyTrackerClient

from .const import (
    CONF_DEVICE_UUID,
    CONFIG_ENTRY_MINOR_VERSION,
    CONFIG_ENTRY_VERSION,
    DEVICE_NAME,
    DOMAIN,  # Core PR 6
    STORAGE_VERSION,
    is_account_identifier,  # Core PR 6
)
from .coordinator import (
    BabyTrackerConfigEntry,
    BabyTrackerCoordinator,
    storage_key,
)
from .fork_services import async_setup_fork_services  # Fork
from .legacy import LEGACY_VERSIONS, async_migrate_legacy_entry
from .sentences import ISSUE_CUSTOM_SENTENCES, async_watch_sentences  # Fork
from .services import async_setup_services  # Core PR 9
from .sleep_source import async_start_sleep_sources, sleep_source_storage_key  # Fork
from .sync_group import forget_group_change  # Core PR 27
from .timer_state import (  # Core PR 18
    nursing_storage_key,
    pump_storage_key,  # Core PR 21
)
from .writes import forget_gap  # Core PR 11

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,  # Core PR 8
    Platform.BUTTON,  # Core PR 14
    Platform.CALENDAR,  # Fork
    Platform.EVENT,  # Fork
    Platform.IMAGE,  # Core PR 23
    Platform.NUMBER,  # Fork
    Platform.SELECT,  # Fork
    Platform.SENSOR,
    Platform.SWITCH,  # Core PR 17
]

# Core PR 9
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


# Core PR 9
async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions, which belong to the integration rather than to one entry."""
    async_setup_services(hass)
    async_setup_fork_services(hass)  # Fork
    return True


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BabyTrackerConfigEntry,
) -> bool:  # Core: ) -> None:
    """Sign in, load or backfill the records, and set up the sensors."""
    # The service authenticates by cookie, so this client gets a session of its own.
    session = async_create_clientsession(hass)
    client = BabyTrackerClient(
        entry.data[CONF_EMAIL],
        entry.data[CONF_PASSWORD],
        entry.data[CONF_DEVICE_UUID],
        DEVICE_NAME,
        session=session,
    )
    # Runs on unload and also when setup fails, so the client is never left open.
    entry.async_on_unload(client.close)
    coordinator = BabyTrackerCoordinator(hass, entry, client, session)
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator
    await async_start_sleep_sources(hass, coordinator)  # Fork
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    async_watch_sentences(hass, entry)  # Fork: the Assist sentences (sentences.py)
    return True  # HACS-only: core's entry methods return None (2026.11 and later)


async def async_migrate_entry(hass: HomeAssistant, entry: BabyTrackerConfigEntry) -> bool:
    """Bring an entry made by Baby Tracker 1.x up to this version, once."""
    if entry.version > CONFIG_ENTRY_VERSION:
        # The entry's layout comes from a newer release than this one: don't guess at it.
        return False
    if entry.version in LEGACY_VERSIONS:
        await async_migrate_legacy_entry(hass, entry)
        hass.config_entries.async_update_entry(
            entry, version=CONFIG_ENTRY_VERSION, minor_version=CONFIG_ENTRY_MINOR_VERSION
        )
    return True


async def async_unload_entry(
    hass: HomeAssistant,
    entry: BabyTrackerConfigEntry,
) -> bool:  # Core: ) -> None:
    """Unload the platforms. The coordinator stops and the client closes through the entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)  # HACS-only
    # Core: await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: BabyTrackerConfigEntry) -> None:
    """Delete what the entry saved."""
    forget_gap(hass, entry.entry_id)  # Core PR 11
    forget_group_change(hass, entry.entry_id)  # Core PR 27
    await Store(hass, STORAGE_VERSION, storage_key(entry.entry_id)).async_remove()
    # Core PR 18
    await Store(hass, STORAGE_VERSION, nursing_storage_key(entry.entry_id)).async_remove()
    # Core PR 21
    await Store(hass, STORAGE_VERSION, pump_storage_key(entry.entry_id)).async_remove()
    # Fork
    await Store(hass, STORAGE_VERSION, sleep_source_storage_key(entry.entry_id)).async_remove()
    if not hass.config_entries.async_loaded_entries(DOMAIN):
        ir.async_delete_issue(hass, DOMAIN, ISSUE_CUSTOM_SENTENCES)


# Core PR 6
async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: BabyTrackerConfigEntry, device_entry: dr.DeviceEntry
) -> bool:
    """Let a baby that has left the account be deleted from the device page.

    A baby still in the account's data can't be removed, and neither can the account's own
    device: the next sync would bring the baby back, and the account's device holds its pump
    sensor. With the entry not loaded there's no data to go by, so nothing can be removed.
    """
    if entry.state is not ConfigEntryState.LOADED:
        return False
    identifiers = {value for domain, value in device_entry.identifiers if domain == DOMAIN}
    if any(is_account_identifier(value) for value in identifiers):
        return False
    return not any(value in entry.runtime_data.data.babies for value in identifiers)
