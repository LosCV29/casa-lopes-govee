"""Settings kept in Home Assistant.

Lights: transition times, turn-on brightness. Thermometers: target temperature.
"""

from typing import override

from homeassistant.components.number import NumberDeviceClass, NumberMode, RestoreNumber
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import MAX_TRANSITION_SECONDS, TRANSITION_OFF, TRANSITION_ON
from .coordinator import GoveeBluetoothCoordinator, GoveeConfigEntry
from .entity import GoveeThermometerEntity, govee_device_info
from .session import GoveeLight as GoveeDevice
from .thermometer import ThermometerListener

# (direction, translation key)
TRANSITION_NUMBERS: tuple[tuple[str, str], ...] = (
    (TRANSITION_ON, "on_transition_time"),
    (TRANSITION_OFF, "off_transition_time"),
)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: GoveeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the lights' numbers and the thermometers' target."""

    coordinator = config_entry.runtime_data
    for device in coordinator.devices:
        async_add_entities(
            [
                *(
                    GoveeTransitionTimeNumber(coordinator, device, direction, key)
                    for direction, key in TRANSITION_NUMBERS
                ),
                GoveeTurnOnBrightnessNumber(coordinator, device),
            ]
        )
    async_add_entities(
        GoveeTargetTemperature(listener) for listener in coordinator.thermometers
    )


class GoveeTransitionTimeNumber(RestoreNumber):
    """Seconds a light takes to fade on or off when the call gives no transition.

    The value lives in Home Assistant, not in the light: the fade is done by
    this integration sending brightness steps.
    """

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG
    _attr_device_class = NumberDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    _attr_native_min_value = 0
    _attr_native_max_value = MAX_TRANSITION_SECONDS
    _attr_native_step = 0.5
    _attr_mode = NumberMode.BOX
    _attr_should_poll = False

    def __init__(
        self,
        coordinator: GoveeBluetoothCoordinator,
        device: GoveeDevice,
        direction: str,
        translation_key: str,
    ) -> None:
        """Initialize the number."""
        self._coordinator = coordinator
        self._device = device
        self._direction = direction
        self._attr_translation_key = translation_key
        self._attr_unique_id = f"{device.fingerprint}_{translation_key}"
        self._attr_device_info = govee_device_info(device)
        self._attr_native_value = 0.0

    @override
    async def async_added_to_hass(self) -> None:
        """Restore the stored transition time."""
        await super().async_added_to_hass()
        if (last := await self.async_get_last_number_data()) and (
            last.native_value is not None
        ):
            self._attr_native_value = min(
                float(MAX_TRANSITION_SECONDS), max(0.0, float(last.native_value))
            )
        self._coordinator.set_default_transition(
            self._device, self._direction, self._attr_native_value
        )

    @override
    async def async_set_native_value(self, value: float) -> None:
        """Store a new default transition time."""
        self._attr_native_value = value
        self._coordinator.set_default_transition(self._device, self._direction, value)
        self.async_write_ha_state()


class GoveeTurnOnBrightnessNumber(RestoreNumber):
    """Brightness a light is set to when it is switched on; 0 leaves it as it was.

    Applies when the light is off and the call gives no brightness of its own.
    The value lives in Home Assistant, not in the light.
    """

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "turn_on_brightness"
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_mode = NumberMode.BOX
    _attr_should_poll = False

    def __init__(
        self, coordinator: GoveeBluetoothCoordinator, device: GoveeDevice
    ) -> None:
        """Initialize the number."""
        self._coordinator = coordinator
        self._device = device
        self._attr_unique_id = f"{device.fingerprint}_turn_on_brightness"
        self._attr_device_info = govee_device_info(device)
        self._attr_native_value = 0.0

    @override
    async def async_added_to_hass(self) -> None:
        """Restore the stored brightness."""
        await super().async_added_to_hass()
        if (last := await self.async_get_last_number_data()) and (
            last.native_value is not None
        ):
            self._attr_native_value = min(100.0, max(0.0, float(last.native_value)))
        self._coordinator.set_turn_on_brightness(
            self._device, int(self._attr_native_value)
        )

    @override
    async def async_set_native_value(self, value: float) -> None:
        """Store a new turn-on brightness."""
        self._attr_native_value = value
        self._coordinator.set_turn_on_brightness(self._device, int(value))
        self.async_write_ha_state()


class GoveeTargetTemperature(GoveeThermometerEntity, RestoreNumber):
    """Temperature the coldest probe has to reach."""

    _attr_translation_key = "target_temperature"
    _attr_device_class = NumberDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.FAHRENHEIT
    _attr_native_min_value = 100
    _attr_native_max_value = 210
    _attr_native_step = 1
    _attr_mode = NumberMode.BOX

    def __init__(self, listener: ThermometerListener) -> None:
        """Initialize the number."""
        super().__init__(listener, "target_temperature")

    @override
    async def async_added_to_hass(self) -> None:
        """Restore the stored target."""
        await super().async_added_to_hass()
        if (last := await self.async_get_last_number_data()) and (
            last.native_value is not None
        ):
            await self.async_set_native_value(float(last.native_value))

    @property
    @override
    def native_value(self) -> float:
        """Return the target in Fahrenheit."""
        return self._listener.cook.target_f

    @override
    async def async_set_native_value(self, value: float) -> None:
        """Store a new target."""
        self._listener.cook.target_f = value
        self._listener.async_tell()
