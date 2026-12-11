"""Scene dropdown for Casa Lopes Govee lights.

The same scenes as the light's effect list. Choosing one calls the light, so
the light stays the only place a scene is set and remembered.
"""

from typing import override

from govee_local_api import GoveeDevice, GoveeLightFeatures

from homeassistant.components.light import ATTR_EFFECT, DOMAIN as LIGHT_DOMAIN
from homeassistant.components.select import SelectEntity
from homeassistant.const import ATTR_ENTITY_ID, SERVICE_TURN_ON
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import GoveeLocalApiCoordinator, GoveeLocalConfigEntry
from .entity import govee_device_info

NONE_SCENE = "none"


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: GoveeLocalConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the scene dropdowns."""

    coordinator = config_entry.runtime_data

    @callback
    def add_device(device: GoveeDevice) -> None:
        capabilities = device.capabilities
        if (
            capabilities
            and GoveeLightFeatures.SCENES & capabilities.features
            and capabilities.scenes
        ):
            async_add_entities([GoveeSceneSelect(coordinator, device)])

    for device in coordinator.devices:
        add_device(device)

    coordinator.async_add_discovery_listener(add_device)


class GoveeSceneSelect(CoordinatorEntity[GoveeLocalApiCoordinator], SelectEntity):
    """The scene a light was last put in through Home Assistant.

    A light does not report its scene, so a scene started in the Govee app
    is not shown here.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "scene"

    def __init__(
        self, coordinator: GoveeLocalApiCoordinator, device: GoveeDevice
    ) -> None:
        """Initialize the dropdown."""
        super().__init__(coordinator)
        self._device = device
        self._attr_unique_id = f"{device.fingerprint}_scene"
        self._attr_device_info = govee_device_info(coordinator, device)
        self._attr_options = [NONE_SCENE, *device.capabilities.scenes.keys()]

    @property
    @override
    def available(self) -> bool:
        """Return True while the light answers on the LAN; scenes are LAN only."""
        return super().available and self.coordinator.lan_reachable(self._device)

    @property
    @override
    def current_option(self) -> str:
        """Return the active scene, or none."""
        return self.coordinator.active_scene(self._device) or NONE_SCENE

    @override
    async def async_select_option(self, option: str) -> None:
        """Start a scene by calling the light with it as the effect."""
        light = er.async_get(self.hass).async_get_entity_id(
            LIGHT_DOMAIN, DOMAIN, self._device.fingerprint
        )
        if light is None:
            raise HomeAssistantError(
                f"No light entity found for Govee {self._device.sku}"
            )
        await self.hass.services.async_call(
            LIGHT_DOMAIN,
            SERVICE_TURN_ON,
            {ATTR_ENTITY_ID: light, ATTR_EFFECT: option},
            blocking=True,
            context=self._context,
        )
