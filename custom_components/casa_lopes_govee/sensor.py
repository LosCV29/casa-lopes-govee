"""Sensors for Casa Lopes Govee.

Lights: connection, firmware, last seen. Thermometers: one temperature per
probe, battery, last seen.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import override

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTemperature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONNECTIONS
from .coordinator import GoveeBluetoothCoordinator, GoveeConfigEntry
from .entity import govee_device_info, thermometer_device_info
from .session import GoveeLight
from .thermometer import GoveeThermometer, ThermometerListener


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
    """Set up the lights' diagnostic sensors and the thermometers' readings."""

    coordinator = config_entry.runtime_data
    async_add_entities(
        GoveeDiagnosticSensor(coordinator, device, description)
        for device in coordinator.devices
        for description in SENSORS
    )
    for listener in coordinator.thermometers:
        async_add_entities(
            [
                *(
                    GoveeProbeTemperature(listener, probe)
                    for probe in listener.thermometer.probes
                ),
                GoveeThermometerBattery(listener),
                GoveeThermometerLastSeen(listener),
            ]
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


class GoveeThermometerSensor(SensorEntity):
    """A value a thermometer broadcasts; updated the moment it is heard."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, listener: ThermometerListener, key: str) -> None:
        """Initialize the sensor."""
        self._listener = listener
        self._thermometer: GoveeThermometer = listener.thermometer
        self._attr_unique_id = f"{self._thermometer.address}_{key}"
        self._attr_device_info = thermometer_device_info(self._thermometer)

    @override
    async def async_added_to_hass(self) -> None:
        """Hear the thermometer's broadcasts."""
        self.async_on_remove(self._listener.async_add_listener(self._async_changed))

    @callback
    def _async_changed(self) -> None:
        self.async_write_ha_state()


class GoveeProbeTemperature(GoveeThermometerSensor):
    """Temperature of one probe. Unavailable while its socket is empty."""

    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_suggested_display_precision = 0
    _attr_translation_key = "probe_temperature"

    def __init__(self, listener: ThermometerListener, probe: int) -> None:
        """Initialize the sensor."""
        super().__init__(listener, f"probe_{probe}_temperature")
        self._probe = probe
        self._attr_translation_placeholders = {"probe": str(probe)}

    @property
    @override
    def available(self) -> bool:
        """Return True while the probe is plugged in and broadcasts are heard."""
        return self._thermometer.temperature(self._probe) is not None

    @property
    @override
    def native_value(self) -> float | None:
        """Return the probe's temperature in Celsius."""
        return self._thermometer.temperature(self._probe)


class GoveeThermometerBattery(GoveeThermometerSensor):
    """Battery level of the thermometer's base."""

    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, listener: ThermometerListener) -> None:
        """Initialize the sensor."""
        super().__init__(listener, "battery")

    @property
    @override
    def native_value(self) -> int | None:
        """Return the battery percent last broadcast."""
        return self._thermometer.battery


class GoveeThermometerLastSeen(GoveeThermometerSensor):
    """When the thermometer was last heard, to the minute."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_translation_key = "last_seen"

    def __init__(self, listener: ThermometerListener) -> None:
        """Initialize the sensor."""
        super().__init__(listener, "last_seen")

    @property
    @override
    def native_value(self) -> datetime | None:
        """Return when the last broadcast was heard."""
        return self._thermometer.last_seen
