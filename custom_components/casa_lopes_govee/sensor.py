"""Diagnostic sensors for Casa Lopes Govee: firmware versions and IP address."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import override

from govee_local_api import GoveeDevice

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONNECTIONS, SCAN_KEY_BLE_FIRMWARE, SCAN_KEY_WIFI_FIRMWARE
from .coordinator import GoveeLocalApiCoordinator, GoveeLocalConfigEntry
from .entity import govee_device_info


@dataclass(frozen=True, kw_only=True)
class GoveeSensorDescription(SensorEntityDescription):
    """Describes a Casa Lopes Govee diagnostic sensor."""

    value_fn: Callable[[GoveeLocalApiCoordinator, GoveeDevice], str | None]


SENSORS: tuple[GoveeSensorDescription, ...] = (
    GoveeSensorDescription(
        key="connection",
        translation_key="connection",
        device_class=SensorDeviceClass.ENUM,
        options=CONNECTIONS,
        value_fn=lambda coordinator, device: coordinator.connection(device),
    ),
    GoveeSensorDescription(
        key="wifi_firmware",
        translation_key="wifi_firmware",
        value_fn=lambda coordinator, device: coordinator.scan_info(device).get(
            SCAN_KEY_WIFI_FIRMWARE
        ),
    ),
    GoveeSensorDescription(
        key="bluetooth_firmware",
        translation_key="bluetooth_firmware",
        value_fn=lambda coordinator, device: coordinator.scan_info(device).get(
            SCAN_KEY_BLE_FIRMWARE
        ),
    ),
    GoveeSensorDescription(
        key="ip_address",
        translation_key="ip_address",
        value_fn=lambda coordinator, device: device.ip,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: GoveeLocalConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the diagnostic sensors."""

    coordinator = config_entry.runtime_data

    @callback
    def add_device(device: GoveeDevice) -> None:
        async_add_entities(
            GoveeDiagnosticSensor(coordinator, device, description)
            for description in SENSORS
        )

    for device in coordinator.devices:
        add_device(device)

    coordinator.async_add_discovery_listener(add_device)


class GoveeDiagnosticSensor(CoordinatorEntity[GoveeLocalApiCoordinator], SensorEntity):
    """A value the light reports about itself over the LAN."""

    entity_description: GoveeSensorDescription
    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        coordinator: GoveeLocalApiCoordinator,
        device: GoveeDevice,
        description: GoveeSensorDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self.entity_description = description
        self._device = device
        self._attr_unique_id = f"{device.fingerprint}_{description.key}"
        self._attr_device_info = govee_device_info(coordinator, device)

    @property
    @override
    def native_value(self) -> str | None:
        """Return the last value reported by the light."""
        return self.entity_description.value_fn(self.coordinator, self._device)
