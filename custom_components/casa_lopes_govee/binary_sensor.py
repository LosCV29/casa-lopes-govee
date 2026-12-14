"""Bluetooth connectivity of Casa Lopes Govee lights."""

from typing import override

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import GoveeBluetoothCoordinator, GoveeConfigEntry
from .entity import govee_device_info
from .session import GoveeLight


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: GoveeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the connectivity sensors."""

    coordinator = config_entry.runtime_data
    async_add_entities(
        GoveeConnectivitySensor(coordinator, device) for device in coordinator.devices
    )


class GoveeConnectivitySensor(
    CoordinatorEntity[GoveeBluetoothCoordinator], BinarySensorEntity
):
    """On while the Bluetooth link to the light is up."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    def __init__(
        self, coordinator: GoveeBluetoothCoordinator, device: GoveeLight
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._device = device
        self._attr_unique_id = f"{device.fingerprint}_connectivity"
        self._attr_device_info = govee_device_info(device)

    @property
    @override
    def is_on(self) -> bool:
        """Return True while the Bluetooth link is up."""
        return self.coordinator.connected(self._device)
