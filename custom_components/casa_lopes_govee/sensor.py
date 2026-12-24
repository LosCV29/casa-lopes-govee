"""Sensors for Casa Lopes Govee.

Lights: connection, firmware, last seen. Thermometers: one temperature per
probe, battery, last seen, and what a cook adds (see cook.py): coldest probe,
rate of rise, ready time, cook time and start.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, override

from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONNECTIONS
from .coordinator import GoveeBluetoothCoordinator, GoveeConfigEntry
from .entity import GoveeThermometerEntity, govee_device_info
from .session import GoveeLight
from .thermometer import ThermometerListener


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
                GoveeColdestProbe(listener),
                GoveeRateOfRise(listener),
                GoveeReadyAt(listener),
                GoveeCookTime(listener),
                GoveeCookStarted(listener),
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


class GoveeProbeTemperature(GoveeThermometerEntity, SensorEntity):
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


class GoveeThermometerBattery(GoveeThermometerEntity, SensorEntity):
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


class GoveeThermometerLastSeen(GoveeThermometerEntity, SensorEntity):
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


class GoveeColdestProbe(GoveeThermometerEntity, SensorEntity):
    """Lowest temperature among the probes in the meat."""

    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_suggested_display_precision = 0
    _attr_translation_key = "coldest_probe"

    def __init__(self, listener: ThermometerListener) -> None:
        """Initialize the sensor."""
        super().__init__(listener, "coldest_probe")

    @property
    @override
    def available(self) -> bool:
        """Return True while at least one probe counts."""
        return self._listener.cook.coldest_temperature() is not None

    @property
    @override
    def native_value(self) -> float | None:
        """Return the lowest temperature in Celsius."""
        return self._listener.cook.coldest_temperature()

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return which probe it is and which ones were compared."""
        return {
            "probe": self._listener.cook.coldest_probe(),
            "probes_counted": self._listener.cook.probes_counted(),
        }


class GoveeRateOfRise(GoveeThermometerEntity, SensorEntity):
    """How fast the coldest probe is rising. Unknown for the first 15 minutes."""

    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = "°F/h"
    _attr_translation_key = "rate_of_rise"

    def __init__(self, listener: ThermometerListener) -> None:
        """Initialize the sensor."""
        super().__init__(listener, "rate_of_rise")

    @property
    @override
    def native_value(self) -> int | None:
        """Return the rise in Fahrenheit per hour."""
        return self._listener.cook.rate_f_per_hour()


class GoveeReadyAt(GoveeThermometerEntity, SensorEntity):
    """When the coldest probe should reach the target, roughly."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_translation_key = "ready_at"

    def __init__(self, listener: ThermometerListener) -> None:
        """Initialize the sensor."""
        super().__init__(listener, "ready_at")

    @property
    @override
    def native_value(self) -> datetime | None:
        """Return the estimate, to five minutes."""
        return self._listener.cook.ready_at()


class GoveeCookTime(GoveeThermometerEntity, SensorEntity):
    """How long the cook has been running."""

    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_translation_key = "cook_time"

    def __init__(self, listener: ThermometerListener) -> None:
        """Initialize the sensor."""
        super().__init__(listener, "cook_time")

    @property
    @override
    def native_value(self) -> int | None:
        """Return whole minutes since the start."""
        return self._listener.cook.minutes()


class GoveeCookStarted(GoveeThermometerEntity, RestoreSensor):
    """When the cook started. Survives a restart, and the clock with it."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_translation_key = "cook_started"

    def __init__(self, listener: ThermometerListener) -> None:
        """Initialize the sensor."""
        super().__init__(listener, "cook_started")

    @override
    async def async_added_to_hass(self) -> None:
        """Pick a running cook up again."""
        await super().async_added_to_hass()
        if (last := await self.async_get_last_sensor_data()) and isinstance(
            last.native_value, datetime
        ):
            self._listener.cook.started = last.native_value
            self._listener.async_tell()

    @property
    @override
    def native_value(self) -> datetime | None:
        """Return the start time; None when no cook is running."""
        return self._listener.cook.started
