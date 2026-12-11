"""Diagnostic sensors for Casa Lopes Govee: connection, versions, address, timing."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import override

from govee_local_api import GoveeDevice

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    CONNECTIONS,
    SCAN_KEY_BLE_FIRMWARE,
    SCAN_KEY_BLE_HARDWARE,
    SCAN_KEY_WIFI_FIRMWARE,
    SCAN_KEY_WIFI_HARDWARE,
)
from .coordinator import GoveeLocalApiCoordinator, GoveeLocalConfigEntry
from .entity import govee_device_info


@dataclass(frozen=True, kw_only=True)
class GoveeSensorDescription(SensorEntityDescription):
    """Describes a Casa Lopes Govee diagnostic sensor."""

    value_fn: Callable[
        [GoveeLocalApiCoordinator, GoveeDevice], str | int | datetime | None
    ]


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
    GoveeSensorDescription(
        key="wifi_hardware",
        translation_key="wifi_hardware",
        value_fn=lambda coordinator, device: coordinator.scan_info(device).get(
            SCAN_KEY_WIFI_HARDWARE
        ),
    ),
    GoveeSensorDescription(
        key="bluetooth_hardware",
        translation_key="bluetooth_hardware",
        value_fn=lambda coordinator, device: coordinator.scan_info(device).get(
            SCAN_KEY_BLE_HARDWARE
        ),
    ),
    GoveeSensorDescription(
        key="last_seen",
        translation_key="last_seen",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda coordinator, device: coordinator.last_seen(device),
    ),
    GoveeSensorDescription(
        key="response_time",
        translation_key="response_time",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MILLISECONDS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value_fn=lambda coordinator, device: coordinator.response_time_ms(device),
    ),
    GoveeSensorDescription(
        key="commands_resent",
        translation_key="commands_resent",
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda coordinator, device: coordinator.commands_resent(device),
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
    def native_value(self) -> str | int | datetime | None:
        """Return the last value reported by the light."""
        return self.entity_description.value_fn(self.coordinator, self._device)
