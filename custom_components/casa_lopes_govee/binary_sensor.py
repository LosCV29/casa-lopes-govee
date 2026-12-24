"""Bluetooth connectivity of lights, and lost readings of a running cook."""

from typing import Any, override

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import GoveeBluetoothCoordinator, GoveeConfigEntry
from .entity import GoveeThermometerEntity, govee_device_info
from .session import GoveeLight
from .thermometer import ThermometerListener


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
    async_add_entities(
        GoveeCookProblem(listener) for listener in coordinator.thermometers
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


class GoveeCookProblem(GoveeThermometerEntity, BinarySensorEntity):
    """On when a running cook loses the thermometer or one of its probes."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_translation_key = "cook_problem"

    def __init__(self, listener: ThermometerListener) -> None:
        """Initialize the sensor."""
        super().__init__(listener, "cook_problem")

    @property
    @override
    def is_on(self) -> bool:
        """Return True while readings that should be there are missing."""
        return self._listener.cook.problem() is not None

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return what is wrong, in words."""
        return {"reason": self._listener.cook.problem()}
