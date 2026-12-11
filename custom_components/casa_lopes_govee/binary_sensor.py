"""Wi-Fi connectivity of Casa Lopes Govee lights."""

from typing import override

from govee_local_api import GoveeDevice

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import GoveeLocalApiCoordinator, GoveeLocalConfigEntry
from .entity import govee_device_info


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: GoveeLocalConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the connectivity sensors."""

    coordinator = config_entry.runtime_data

    @callback
    def add_device(device: GoveeDevice) -> None:
        async_add_entities([GoveeConnectivitySensor(coordinator, device)])

    for device in coordinator.devices:
        add_device(device)

    coordinator.async_add_discovery_listener(add_device)


class GoveeConnectivitySensor(
    CoordinatorEntity[GoveeLocalApiCoordinator], BinarySensorEntity
):
    """On while the light answers on the LAN; off once it has stopped answering."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    def __init__(
        self, coordinator: GoveeLocalApiCoordinator, device: GoveeDevice
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._device = device
        self._attr_unique_id = f"{device.fingerprint}_connectivity"
        self._attr_device_info = govee_device_info(coordinator, device)

    @property
    @override
    def is_on(self) -> bool:
        """Return True if the light answered on the LAN recently."""
        return self.coordinator.lan_reachable(self._device)
