"""Diagnostics support for Casa Lopes Govee."""

from typing import Any

from homeassistant.core import HomeAssistant

from .coordinator import GoveeConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: GoveeConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry, without addresses."""
    return {
        "lights": [
            {
                "sku": light.sku,
                "encrypted": light.encrypted,
                "connected": light.connected,
                "on": light.on,
                "brightness": light.brightness,
                "firmware": light.firmware,
                "effect": light.effect,
            }
            for light in entry.runtime_data.devices
        ],
        "thermometers": [
            {
                "sku": listener.thermometer.sku,
                "current": listener.thermometer.current,
                "battery": listener.thermometer.battery,
                "temperatures": dict(listener.thermometer.temperatures),
            }
            for listener in entry.runtime_data.thermometers
        ],
    }
