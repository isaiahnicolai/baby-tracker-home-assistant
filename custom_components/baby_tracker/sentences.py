"""Fork: the Assist sentence files, as Baby Tracker 1.x installed them.

Home Assistant reads custom sentences only from <config>/custom_sentences/<language>/, not from an
integration's folder, and the list of the babies' names has to be in them. So the integration
ships a template (custom_sentences/<language>/baby_tracker.yaml), fills in the real baby names,
and compares the result with the file in the config directory. When it differs, a repair offers
to write it (repairs.py). Nothing is written to the config directory without that confirmation.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN
from .coordinator import BabyTrackerCoordinator

_LOGGER = logging.getLogger(__name__)

ISSUE_CUSTOM_SENTENCES = "custom_sentences"
TEMPLATE_DIR = Path(__file__).parent / "custom_sentences"
FILE_NAME = "baby_tracker.yaml"
HEADER = (
    "# Written by the Baby Tracker integration from the names of your babies (Settings > Repairs"
    " offers to\n# update it when they change). Changes made here are replaced then.\n"
)

_TEMPLATE_SYNTAX = re.compile(r"[\[\]\(\)\{\}<>|]")


def baby_values(names: Iterable[str | None]) -> list[str | dict[str, str]]:
    """Return the entries of the sentences' baby list.

    Each name is matched as it's spoken and answered with the name itself. Characters that mean
    something in a sentence template are left out of what is matched.
    """
    values: list[str | dict[str, str]] = []
    seen: set[str] = set()
    for name in sorted({n.strip() for n in names if n and n.strip()}, key=str.casefold):
        spoken = " ".join(_TEMPLATE_SYNTAX.sub(" ", name).split())
        if not spoken or spoken.casefold() in seen:
            continue
        seen.add(spoken.casefold())
        values.append(name if spoken == name else {"in": spoken, "out": name})
    return values


def render(template: str, names: Iterable[str | None]) -> str:
    """Return the template with the babies' names in its baby list, as the file to install."""
    data: dict[str, Any] = yaml.safe_load(template)
    data["lists"]["baby"]["values"] = baby_values(names)
    dumped: str = yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=10000)
    return HEADER + dumped


def template_languages() -> dict[str, str]:
    """Return {language: template text} for every language the integration has sentences in."""
    return {
        path.parent.name: path.read_text(encoding="utf-8")
        for path in sorted(TEMPLATE_DIR.glob(f"*/{FILE_NAME}"))
    }


def _read(path: str) -> str | None:
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read()
    except OSError:
        return None


def out_of_date(config_path: str, names: list[str | None]) -> list[str]:
    """Return the languages whose installed sentence file is missing or differs (blocking)."""
    stale = []
    for language, template in template_languages().items():
        path = os.path.join(config_path, "custom_sentences", language, FILE_NAME)
        if _read(path) != render(template, names):
            stale.append(language)
    return stale


def write(config_path: str, names: list[str | None]) -> list[str]:
    """Write the sentence files into the config directory (blocking); return their paths."""
    written = []
    for language, template in template_languages().items():
        folder = os.path.join(config_path, "custom_sentences", language)
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, FILE_NAME)
        temporary = path + ".tmp"
        with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(render(template, names))
        os.replace(temporary, path)
        written.append(path)
    return written


def baby_names(hass: HomeAssistant, also: BabyTrackerCoordinator | None = None) -> list[str | None]:
    """Return the names of every loaded account's babies, and of ``also``'s (one setting up)."""
    coordinators = [
        entry.runtime_data for entry in hass.config_entries.async_loaded_entries(DOMAIN)
    ]
    if also is not None and also not in coordinators:
        coordinators.append(also)
    return [baby.name for coordinator in coordinators for baby in coordinator.data.babies.values()]


async def async_check_sentences(
    hass: HomeAssistant, also: BabyTrackerCoordinator | None = None
) -> None:
    """Raise the repair to install the sentences when they're missing or out of date."""
    names = baby_names(hass, also)
    real = [name for name in names if name and name.strip()]
    try:
        stale = (
            await hass.async_add_executor_job(out_of_date, hass.config.path(), names)
            if real
            else []
        )
    except (OSError, ValueError, yaml.YAMLError) as err:
        _LOGGER.debug("Could not check the Assist sentences: %s", err)
        return
    if not stale:
        ir.async_delete_issue(hass, DOMAIN, ISSUE_CUSTOM_SENTENCES)
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        ISSUE_CUSTOM_SENTENCES,
        is_fixable=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key=ISSUE_CUSTOM_SENTENCES,
        # The example commands use one of the account's own babies.
        translation_placeholders={"folder": hass.config.path("custom_sentences"), "baby": real[0]},
    )


async def async_install_sentences(hass: HomeAssistant) -> list[str]:
    """Write the sentence files and ask the conversation agent to read them. Raises OSError."""
    written = await hass.async_add_executor_job(write, hass.config.path(), baby_names(hass))
    _LOGGER.info("Wrote the Baby Tracker Assist sentences: %s", ", ".join(written))
    if hass.services.has_service("conversation", "reload"):
        try:
            await hass.services.async_call("conversation", "reload", {}, blocking=False)
        except HomeAssistantError as err:
            _LOGGER.debug("Could not reload the conversation agent: %s", err)
    ir.async_delete_issue(hass, DOMAIN, ISSUE_CUSTOM_SENTENCES)
    return written


@callback
def async_watch_sentences(hass: HomeAssistant, entry: ConfigEntry[BabyTrackerCoordinator]) -> None:
    """Check the installed sentences now, and again whenever the babies' names change."""
    coordinator = entry.runtime_data
    last: list[str] = []

    @callback
    def changed() -> None:
        names = sorted(baby.name or "" for baby in coordinator.data.babies.values())
        if names == last:
            return
        last[:] = names
        entry.async_create_background_task(
            hass, async_check_sentences(hass, coordinator), "baby_tracker_check_sentences"
        )

    changed()
    entry.async_on_unload(coordinator.async_add_listener(changed))
