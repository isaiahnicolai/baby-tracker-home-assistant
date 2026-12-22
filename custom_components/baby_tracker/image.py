"""Each baby's photo, as an image entity."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, override

from homeassistant.components.image import ImageEntity, ImageEntityDescription
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .coordinator import BabyData, BabyTrackerConfigEntry, BabyTrackerCoordinator
from .entity import BabyTrackerBabyEntity
from .extras import BabyExtras

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class BabyTrackerImageDescription(ImageEntityDescription):
    """An image of one baby: which picture file it shows."""

    file_fn: Callable[[BabyData], str | None] = lambda _baby: None
    # Fork: an image whose file comes from the baby's extras (extras.py), with attributes.
    extras_file_fn: Callable[[BabyExtras], str | None] | None = None
    attributes_fn: Callable[[BabyExtras], dict[str, Any] | None] | None = None


def _latest_attributes(extras: BabyExtras) -> dict[str, Any] | None:
    """Return what the newest photo is attached to, and the baby's other recent photos."""
    if not extras.pictures:
        return None
    return {
        **extras.pictures[0].attributes(),
        "recent": [
            {key: picture.attributes()[key] for key in ("picture_id", "kind", "time")}
            for picture in extras.pictures
        ],
    }


IMAGES: tuple[BabyTrackerImageDescription, ...] = (
    # The baby's photo in the app: its cover photo.
    BabyTrackerImageDescription(
        key="photo",
        translation_key="photo",
        file_fn=lambda baby: baby.photo_file,
    ),
    # Fork: the photo's landscape crop, and the newest photo on any of the baby's records.
    BabyTrackerImageDescription(
        key="photo_landscape",
        translation_key="photo_landscape",
        extras_file_fn=lambda extras: (
            extras.baby.landscape_picture_file if extras.baby is not None else None
        ),
    ),
    BabyTrackerImageDescription(
        key="latest_photo",
        translation_key="latest_photo",
        extras_file_fn=lambda extras: extras.pictures[0].file if extras.pictures else None,
        attributes_fn=_latest_attributes,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BabyTrackerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the images of every baby, and of babies that appear in later syncs."""
    coordinator = entry.runtime_data
    known: set[str] = set()

    @callback
    def _add_new_babies() -> None:
        # A baby that left (its device is removed with it) is new again if it's added back.
        known.intersection_update(coordinator.data.babies)
        new = [baby_id for baby_id in coordinator.data.babies if baby_id not in known]
        known.update(new)
        async_add_entities(
            BabyTrackerImage(coordinator, description, baby_id)
            for baby_id in new
            for description in IMAGES
        )

    _add_new_babies()
    entry.async_on_unload(coordinator.async_add_listener(_add_new_babies))


class BabyTrackerImage(BabyTrackerBabyEntity, ImageEntity):
    """A picture of a baby from the service, downloaded when the frontend asks for it.

    The picture's time moves when its file name does (and at start-up, so it moves after every
    restart or reload), so the frontend asks for it again only then. Nothing is downloaded at sync
    or setup: ``async_image`` asks the coordinator's picture cache, which downloads a file once.
    """

    entity_description: BabyTrackerImageDescription
    _attr_content_type = "image/jpeg"

    def __init__(
        self,
        coordinator: BabyTrackerCoordinator,
        description: BabyTrackerImageDescription,
        baby_id: str,
    ) -> None:
        """Set up an image for one baby."""
        BabyTrackerBabyEntity.__init__(self, coordinator, description, baby_id)
        ImageEntity.__init__(self, coordinator.hass)
        self._shown: str | None = None
        self._note_change()

    def _extras(self) -> BabyExtras | None:
        return self.coordinator.data.extras.get(self._baby_id)

    def _file(self) -> str | None:
        baby = self._baby
        if baby is None:
            return None
        if (extras_fn := self.entity_description.extras_file_fn) is not None:
            extras = self._extras()
            return extras_fn(extras) if extras is not None else None
        return self.entity_description.file_fn(baby)

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return what a fork image's picture is attached to, when it says."""
        attributes_fn = self.entity_description.attributes_fn
        extras = self._extras()
        if attributes_fn is None or extras is None or self._baby is None:
            return None
        return attributes_fn(extras)

    def _note_change(self) -> None:
        """Move the image's time when the file it shows changes, and clear it with no file."""
        file = self._file()
        if file != self._shown:
            self._shown = file
            self._attr_image_last_updated = dt_util.utcnow() if file else None

    @callback
    @override
    def _handle_coordinator_update(self) -> None:
        self._note_change()
        super()._handle_coordinator_update()

    @override
    async def async_image(self) -> bytes | None:
        """Return the picture, downloading it if it's the first request, or None when none."""
        return await self.coordinator.pictures.async_get(self._file())
