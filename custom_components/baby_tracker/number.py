"""Fork: Bottle size, Medicine amount and Tummy time minutes, one set per baby."""

from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .controls import NUMBERS
from .coordinator import BabyTrackerConfigEntry
from .fork_platform import add_per_baby

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BabyTrackerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the numbers for every baby."""
    coordinator = entry.runtime_data
    add_per_baby(
        entry,
        async_add_entities,
        lambda baby_id: [cls(coordinator, description, baby_id) for description, cls in NUMBERS],
    )
