"""Bring a Baby Tracker 1.x config entry onto 2.0, keeping every entity ID.

1.x kept its own SQLite copy of the account and keyed its registry entries by the account's email:
entities ``baby_tracker_<email>_<baby_id>_<key>`` (``..._system_<key>`` and ``..._sync_now`` for
the account), devices ``<email>_<baby_id>`` and ``<email>_system``. 2.0 keys them like the rest of
this integration: ``<baby_id>_<key>`` and ``<entry_id>_<key>``, devices ``<baby_id>`` and the
account identifier. Re-keying in the registry keeps each entity's ID, name, area and history, so
automations and dashboards that name them keep working.

The sync device ID is kept: the library reads this device's own log before it writes, so records
1.x added stay this device's (undo can still delete them) and no new device joins the account.
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
import uuid

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_EMAIL
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from .const import CONF_DEVICE_UUID, DOMAIN, STORAGE_VERSION, account_identifier
from .timer_state import nursing_storage_key

_LOGGER = logging.getLogger(__name__)

# The config entry versions 1.x wrote (1: before each entry had its own sync device; 2: after).
LEGACY_VERSIONS = (1, 2)

# A baby's ID as the app writes it: a UUID, which has no underscore, so it ends at the first one.
_BABY_ID = re.compile(
    r"[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}"
)

# 1.x per-baby keys whose entity 2.0 shows under another key, with the same meaning.
RENAMED_KEYS = {
    "last_feeding": "last_feed",
    "head": "head_circumference",
    "add_bottle": "bottle",
    "add_wet_diaper": "wet_diaper",
    "add_dirty_diaper": "dirty_diaper",
    "add_mixed_diaper": "mixed_diaper",
}

# 1.x keys of entities 2.0 doesn't have: the "... time" sensors repeat what Last diaper, Last feed
# and Last sleep now show (their time), and nothing waits to upload since writes are confirmed.
REMOVED_KEYS = (
    "last_diaper_time",
    "last_feeding_time",
    "last_sleep_time",
    "pending_uploads",
    # The fixed-size bottle and Tylenol buttons, off by default in 1.x since the Bottle and Give
    # medicine buttons replaced them.
    *(f"add_{size}oz_bottle" for size in range(3, 9)),
    "give_tylenol",
)

# 1.x keys of entities that belonged to the account rather than a baby.
ACCOUNT_KEYS = ("sync_now", "force_resync")

# 1.x showed the last pump on every baby; it belongs to the account. The first baby's entity
# becomes the account's (keeping its ID); the others are removed.
PER_BABY_ACCOUNT_KEYS = ("last_pump",)

# The SQLite files 1.x kept in the config directory.
LEGACY_DATABASE = "baby_tracker.db"


def new_unique_id(entry_id: str, email: str, unique_id: str) -> tuple[str | None, bool]:
    """Return a 1.x unique ID's 2.0 form, and whether it is an account-level per-baby entity.

    Returns ``(None, False)`` for an ID that isn't a 1.x one (left alone), and ``("", False)`` for
    one whose entity 2.0 doesn't have (removed).
    """
    prefix = f"{DOMAIN}_{email}_"
    if not unique_id.startswith(prefix):
        return None, False
    rest = unique_id[len(prefix) :]
    if rest.removeprefix("system_") in REMOVED_KEYS:
        return "", False
    if rest in ACCOUNT_KEYS:
        return f"{entry_id}_{rest}", False
    if rest.startswith("system_"):
        return f"{entry_id}_{rest.removeprefix('system_')}", False
    baby_id, _, key = rest.partition("_")
    if not key or not _BABY_ID.fullmatch(baby_id):
        # A name-keyed ID from before 1.x moved to baby IDs: nothing to map it to.
        return None, False
    if key in REMOVED_KEYS:
        return "", False
    if key in PER_BABY_ACCOUNT_KEYS:
        return f"{entry_id}_{key}", True
    return f"{baby_id}_{RENAMED_KEYS.get(key, key)}", False


def _rekey_entities(hass: HomeAssistant, entry: ConfigEntry, email: str) -> None:
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity.platform != DOMAIN:
            continue
        target, shared = new_unique_id(entry.entry_id, email, entity.unique_id)
        if target is None:
            continue
        if not target:
            _LOGGER.info("Removing %s, which 2.0 doesn't have", entity.entity_id)
            registry.async_remove(entity.entity_id)
            continue
        if registry.async_get_entity_id(entity.domain, DOMAIN, target):
            if shared:
                _LOGGER.info("Removing %s: the account's entity covers it", entity.entity_id)
            else:
                _LOGGER.warning("Removing %s: %s already exists", entity.entity_id, target)
            registry.async_remove(entity.entity_id)
            continue
        registry.async_update_entity(entity.entity_id, new_unique_id=target)


def _rekey_devices(hass: HomeAssistant, entry: ConfigEntry, email: str) -> None:
    registry = dr.async_get(hass)
    account = (DOMAIN, f"{email}_system")
    for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
        identifiers = set(device.identifiers)
        for domain, identifier in device.identifiers:
            if domain != DOMAIN:
                continue
            if (domain, identifier) == account:
                new = account_identifier(entry.entry_id)
            elif identifier.startswith(f"{email}_") and _BABY_ID.fullmatch(
                baby_id := identifier[len(email) + 1 :]
            ):
                new = baby_id
            else:
                continue
            identifiers = (identifiers - {(domain, identifier)}) | {(DOMAIN, new)}
        if identifiers != device.identifiers:
            registry.async_update_device(device.id, new_identifiers=identifiers)


def _remove_database(path: str) -> None:
    for suffix in ("", "-wal", "-shm", "-journal"):
        with contextlib.suppress(FileNotFoundError):
            os.remove(path + suffix)


async def async_migrate_legacy_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Move a 1.x entry's registry entries, data and files to 2.0. Safe to run twice."""
    email = entry.data[CONF_EMAIL]
    data = dict(entry.data)
    if not data.get(CONF_DEVICE_UUID):
        # Before 1.x version 2 an entry borrowed another device's identity: give it its own.
        data[CONF_DEVICE_UUID] = str(uuid.uuid4())
    _rekey_entities(hass, entry, email)
    _rekey_devices(hass, entry, email)
    # 1.x's running nursing timers were saved under the key 2.0's timers use, in another shape.
    await Store(hass, STORAGE_VERSION, nursing_storage_key(entry.entry_id)).async_remove()
    await hass.async_add_executor_job(_remove_database, hass.config.path(LEGACY_DATABASE))
    hass.config_entries.async_update_entry(entry, data=data)
