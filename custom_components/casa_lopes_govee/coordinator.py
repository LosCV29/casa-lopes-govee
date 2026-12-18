"""Coordinator for Casa Lopes Govee: one held Bluetooth session per light."""

import asyncio
from datetime import datetime
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import (
    CONF_LIGHTS,
    CONF_THERMOMETERS,
    CONNECTION_BLUETOOTH,
    CONNECTION_OFFLINE,
    IDENTIFY_BLINKS,
    IDENTIFY_INTERVAL,
    TRANSITION_OFF,
    TRANSITION_ON,
)
from .session import FIELD_BRIGHTNESS, FIELD_ON, GoveeLight, LightSession
from .thermometer import THERMOMETER_PROBES, GoveeThermometer, ThermometerListener

_LOGGER = logging.getLogger(__name__)

type GoveeConfigEntry = ConfigEntry[GoveeBluetoothCoordinator]


class GoveeBluetoothCoordinator(DataUpdateCoordinator[None]):
    """Holds the lights and their sessions; entities listen to it for changes.

    Nothing is polled from here. Each session pushes a change the moment the
    light reports one, and this coordinator passes it on to the entities.
    """

    config_entry: GoveeConfigEntry

    def __init__(self, hass: HomeAssistant, config_entry: GoveeConfigEntry) -> None:
        """Create one light and one session per configured light."""
        super().__init__(
            hass=hass,
            logger=_LOGGER,
            config_entry=config_entry,
            name="Casa Lopes Govee",
            update_interval=None,
        )
        self.devices: list[GoveeLight] = [
            GoveeLight(fingerprint=fingerprint, sku=sku)
            for fingerprint, sku in config_entry.data.get(CONF_LIGHTS, {}).items()
        ]
        self._sessions: dict[str, LightSession] = {
            light.fingerprint: LightSession(hass, light, self._async_light_changed)
            for light in self.devices
        }
        # Thermometers are only listened to; their entities hear the listener
        # directly, so a reading every few seconds does not touch the lights.
        self.thermometers: list[ThermometerListener] = [
            ThermometerListener(hass, GoveeThermometer(address=address, sku=sku))
            for address, sku in config_entry.data.get(CONF_THERMOMETERS, {}).items()
            if sku in THERMOMETER_PROBES
        ]
        # Default transition seconds per light, set by the number entities.
        self._transition_defaults: dict[str, dict[str, float]] = {}
        # Brightness percent a light is set to when switched on (0 = leave it).
        self._turn_on_brightness: dict[str, int] = {}

    @callback
    def _async_light_changed(self) -> None:
        self.async_update_listeners()

    def start(self) -> None:
        """Start every session. Each connects in the background."""
        for session in self._sessions.values():
            session.start(self.config_entry.async_create_background_task)
        for listener in self.thermometers:
            listener.start()

    async def async_stop(self) -> None:
        """Close every Bluetooth link and stop listening to thermometers."""
        for listener in self.thermometers:
            listener.stop()
        await asyncio.gather(
            *(session.async_stop() for session in self._sessions.values())
        )

    # -- state -------------------------------------------------------------

    def connected(self, device: GoveeLight) -> bool:
        """Return True while the Bluetooth link to the light is up."""
        return device.connected

    def connection(self, device: GoveeLight) -> str:
        """Return how the light is reached right now."""
        return CONNECTION_BLUETOOTH if device.connected else CONNECTION_OFFLINE

    def is_on(self, device: GoveeLight) -> bool:
        """Return the power state the light last reported."""
        return bool(device.on)

    def brightness_pct(self, device: GoveeLight) -> int:
        """Return the brightness percent the light last reported."""
        return device.brightness or 100

    def last_seen(self, device: GoveeLight) -> datetime | None:
        """Return when the light last sent a frame, to the minute."""
        return device.last_seen

    # -- commands ----------------------------------------------------------

    async def turn_on(self, device: GoveeLight) -> None:
        """Turn on the light."""
        await self._sessions[device.fingerprint].async_set(FIELD_ON, True)

    async def turn_off(self, device: GoveeLight) -> None:
        """Turn off the light."""
        await self._sessions[device.fingerprint].async_set(FIELD_ON, False)

    async def set_brightness(
        self, device: GoveeLight, brightness: int, *, confirm: bool = True
    ) -> None:
        """Set brightness in percent; the steps inside a fade are not read back."""
        await self._sessions[device.fingerprint].async_set(
            FIELD_BRIGHTNESS, brightness, confirm=confirm
        )

    async def set_color(
        self,
        device: GoveeLight,
        rgb: tuple[int, int, int],
        kelvin: int | None = None,
    ) -> None:
        """Set a color, or a white of ``kelvin`` that looks like ``rgb``."""
        await self._sessions[device.fingerprint].async_set_color(rgb, kelvin)

    async def async_refresh_status(self, device: GoveeLight) -> None:
        """Ask one light for its state now."""
        await self._sessions[device.fingerprint].async_query()

    async def async_identify(self, device: GoveeLight) -> None:
        """Blink the light, then leave it in the state it started in."""
        was_on = self.is_on(device)
        for _ in range(IDENTIFY_BLINKS):
            await (self.turn_off(device) if was_on else self.turn_on(device))
            await asyncio.sleep(IDENTIFY_INTERVAL)
            await (self.turn_on(device) if was_on else self.turn_off(device))
            await asyncio.sleep(IDENTIFY_INTERVAL)

    # -- settings kept in Home Assistant ------------------------------------

    def turn_on_brightness(self, device: GoveeLight) -> int:
        """Return the brightness percent the light comes on at; 0 leaves it alone."""
        return self._turn_on_brightness.get(device.fingerprint, 0)

    def set_turn_on_brightness(self, device: GoveeLight, percent: int) -> None:
        """Store the brightness percent the light comes on at."""
        self._turn_on_brightness[device.fingerprint] = percent

    def default_transition(self, device: GoveeLight, direction: str) -> float:
        """Return the default on or off transition in seconds for a light."""
        return self._transition_defaults.get(device.fingerprint, {}).get(direction, 0.0)

    def set_default_transition(
        self, device: GoveeLight, direction: str, seconds: float
    ) -> None:
        """Store the default on or off transition for a light."""
        if direction not in (TRANSITION_ON, TRANSITION_OFF):
            raise ValueError(f"Unknown transition direction: {direction}")
        self._transition_defaults.setdefault(device.fingerprint, {})[direction] = seconds
