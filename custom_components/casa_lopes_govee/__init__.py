"""Casa Lopes Govee: Govee lights and meat thermometers over Bluetooth only."""

import logging

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .const import (
    BLUETOOTH_CONTROL_MODELS,
    CONF_LIGHTS,
    DOMAIN,
    REMOVED_ENTITY_SUFFIXES,
)
from .coordinator import GoveeBluetoothCoordinator, GoveeConfigEntry

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.LIGHT,
    Platform.NUMBER,
    Platform.SENSOR,
    Platform.SWITCH,
]

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass: HomeAssistant, entry: GoveeConfigEntry) -> None:
    """Set up the lights of a config entry and open their Bluetooth links."""

    if CONF_LIGHTS not in entry.data:
        _async_import_lights(hass, entry)
    if not entry.data.get(CONF_LIGHTS):
        raise ConfigEntryError(
            translation_domain=DOMAIN, translation_key="no_lights_configured"
        )
    _async_remove_old_entities(hass, entry)

    coordinator = GoveeBluetoothCoordinator(hass, entry)
    await coordinator.async_load_effects()
    entry.runtime_data = coordinator
    entry.async_on_unload(coordinator.async_stop)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # Entities exist before the links come up, so nothing waits on Bluetooth.
    coordinator.start()


async def async_unload_entry(hass: HomeAssistant, entry: GoveeConfigEntry) -> None:
    """Unload a config entry."""
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)


@callback
def _async_import_lights(hass: HomeAssistant, entry: GoveeConfigEntry) -> None:
    """Take the lights over from the Wi-Fi versions, once.

    Up to 0.6 a light existed once it answered on the LAN, and its id and model
    went into the device registry. Those devices become the list of lights, so
    every entity keeps its id, name and area.
    """
    lights: dict[str, str] = {}
    for device in dr.async_entries_for_config_entry(
        dr.async_get(hass), entry.entry_id
    ):
        fingerprint = next(
            (value for domain, value in device.identifiers if domain == DOMAIN), None
        )
        if fingerprint is None or not device.model_id:
            continue
        if device.model_id not in BLUETOOTH_CONTROL_MODELS:
            _LOGGER.warning(
                "Govee %s (%s) is not a model this integration can drive over "
                "Bluetooth; it is left out",
                device.model_id,
                fingerprint,
            )
            continue
        lights[fingerprint] = device.model_id
    _LOGGER.info("Took over %d lights from the device registry", len(lights))
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_LIGHTS: lights}
    )


@callback
def _async_remove_old_entities(hass: HomeAssistant, entry: GoveeConfigEntry) -> None:
    """Remove the registry entries of entities that only existed over Wi-Fi."""
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity.unique_id.endswith(REMOVED_ENTITY_SUFFIXES):
            _LOGGER.info("Removing %s, which was a Wi-Fi only entity", entity.entity_id)
            registry.async_remove(entity.entity_id)
