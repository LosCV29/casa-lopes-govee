"""Buttons for Casa Lopes Govee lights: refresh the status, identify the light."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import override

from govee_local_api import GoveeDevice

from homeassistant.components.button import (
    ButtonDeviceClass,
    ButtonEntity,
    ButtonEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import GoveeLocalApiCoordinator, GoveeLocalConfigEntry
from .entity import govee_device_info


@dataclass(frozen=True, kw_only=True)
class GoveeButtonDescription(ButtonEntityDescription):
    """Describes a Casa Lopes Govee button."""

    press_fn: Callable[[GoveeLocalApiCoordinator, GoveeDevice], Awaitable[None]]


BUTTONS: tuple[GoveeButtonDescription, ...] = (
    GoveeButtonDescription(
        key="refresh",
        translation_key="refresh",
        entity_category=EntityCategory.DIAGNOSTIC,
        press_fn=lambda coordinator, device: coordinator.async_refresh_status(device),
    ),
    GoveeButtonDescription(
        key="identify",
        device_class=ButtonDeviceClass.IDENTIFY,
        entity_category=EntityCategory.CONFIG,
        press_fn=lambda coordinator, device: coordinator.async_identify(device),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: GoveeLocalConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the buttons."""

    coordinator = config_entry.runtime_data

    @callback
    def add_device(device: GoveeDevice) -> None:
        async_add_entities(
            GoveeButton(coordinator, device, description) for description in BUTTONS
        )

    for device in coordinator.devices:
        add_device(device)

    coordinator.async_add_discovery_listener(add_device)


class GoveeButton(CoordinatorEntity[GoveeLocalApiCoordinator], ButtonEntity):
    """A one-shot action on a light."""

    entity_description: GoveeButtonDescription
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: GoveeLocalApiCoordinator,
        device: GoveeDevice,
        description: GoveeButtonDescription,
    ) -> None:
        """Initialize the button."""
        super().__init__(coordinator)
        self.entity_description = description
        self._device = device
        self._attr_unique_id = f"{device.fingerprint}_{description.key}"
        self._attr_device_info = govee_device_info(coordinator, device)

    @property
    @override
    def available(self) -> bool:
        """Return True while the light answers on the LAN."""
        return super().available and self.coordinator.lan_reachable(self._device)

    @override
    async def async_press(self) -> None:
        """Run the action."""
        await self.entity_description.press_fn(self.coordinator, self._device)
