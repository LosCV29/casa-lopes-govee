"""Diagnostic sensors for Casa Lopes Govee: connection, firmware, last seen."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import override

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONNECTIONS
from .coordinator import GoveeBluetoothCoordinator, GoveeConfigEntry
from .entity import govee_device_info
from .session import GoveeLight


@dataclass(frozen=True, kw_only=True)
class GoveeSensorDescription(SensorEntityDescription):
    """Describes a Casa Lopes Govee diagnostic sensor."""

    value_fn: Callable[
        [GoveeBluetoothCoordinator, GoveeLight], str | int | datetime | None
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
        key="bluetooth_firmware",
        translation_key="bluetooth_firmware",
        value_fn=lambda coordinator, device: device.firmware,
    ),
    GoveeSensorDescription(
        key="last_seen",
        translation_key="last_seen",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda coordinator, device: coordinator.last_seen(device),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: GoveeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the diagnostic sensors."""

    coordinator = config_entry.runtime_data
    async_add_entities(
        GoveeDiagnosticSensor(coordinator, device, description)
        for device in coordinator.devices
        for description in SENSORS
    )


class GoveeDiagnosticSensor(
    CoordinatorEntity[GoveeBluetoothCoordinator], SensorEntity
):
    """A value the light reports about itself over Bluetooth."""

    entity_description: GoveeSensorDescription
    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        coordinator: GoveeBluetoothCoordinator,
        device: GoveeLight,
        description: GoveeSensorDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self.entity_description = description
        self._device = device
        self._attr_unique_id = f"{device.fingerprint}_{description.key}"
        self._attr_device_info = govee_device_info(device)

    @property
    @override
    def native_value(self) -> str | int | datetime | None:
        """Return the last value reported by the light."""
        return self.entity_description.value_fn(self.coordinator, self._device)
