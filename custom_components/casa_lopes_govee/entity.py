"""Shared device description for Casa Lopes Govee entities."""

from typing import override

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN, MANUFACTURER
from .session import GoveeLight
from .thermometer import GoveeThermometer, ThermometerListener


def govee_device_info(device: GoveeLight) -> DeviceInfo:
    """Return the device registry entry shared by all entities of a light."""
    return DeviceInfo(
        identifiers={(DOMAIN, device.fingerprint)},
        name=device.sku,
        manufacturer=MANUFACTURER,
        model_id=device.sku,
        serial_number=device.fingerprint,
    )


def thermometer_device_info(thermometer: GoveeThermometer) -> DeviceInfo:
    """Return the device registry entry shared by a thermometer's entities."""
    return DeviceInfo(
        identifiers={(DOMAIN, thermometer.address)},
        name=thermometer.sku,
        manufacturer=MANUFACTURER,
        model_id=thermometer.sku,
    )


class GoveeThermometerEntity(Entity):
    """An entity of a thermometer; updated the moment it is heard."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, listener: ThermometerListener, key: str) -> None:
        """Initialize the entity."""
        self._listener = listener
        self._thermometer: GoveeThermometer = listener.thermometer
        self._attr_unique_id = f"{self._thermometer.address}_{key}"
        self._attr_device_info = thermometer_device_info(self._thermometer)

    @override
    async def async_added_to_hass(self) -> None:
        """Hear the thermometer's broadcasts."""
        await super().async_added_to_hass()
        self.async_on_remove(self._listener.async_add_listener(self._async_changed))

    @callback
    def _async_changed(self) -> None:
        self.async_write_ha_state()
