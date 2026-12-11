"""Coordinator for Govee light local."""

import asyncio
from collections import deque
from collections.abc import Callable
from datetime import datetime
import logging
from statistics import median
import time
from typing import Any, override

from govee_local_api import GoveeController, GoveeDevice

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from . import ble
from .confirm import (
    FIELD_BRIGHTNESS,
    FIELD_KELVIN,
    FIELD_ON,
    FIELD_RGB,
    CommandConfirmer,
    State,
)
from .const import (
    CLEANUP_TIMEOUT,
    CLEANUP_WAIT_TIMEOUT,
    CONF_DISCOVERY_INTERVAL_DEFAULT,
    CONF_LISTENING_PORT_DEFAULT,
    CONF_MULTICAST_ADDRESS_DEFAULT,
    BLUETOOTH_CONTROL_MODELS,
    COLOR_READBACK_MODELS,
    CONF_DEVICES,
    CONF_TARGET_PORT_DEFAULT,
    CONNECTION_BLUETOOTH,
    CONNECTION_OFFLINE,
    CONNECTION_WIFI,
    DEVICE_TIMEOUT,
    DOMAIN,
    IDENTIFY_BLINKS,
    IDENTIFY_INTERVAL,
    REFRESH_TIMEOUT,
    RESPONSE_SAMPLES,
    SCAN_INFO_KEYS,
    SCAN_INTERVAL,
    STATUS_REQUEST_DELAY,
    TRANSITION_OFF,
    TRANSITION_ON,
)

_LOGGER = logging.getLogger(__name__)

type GoveeLocalConfigEntry = ConfigEntry[GoveeLocalApiCoordinator]


def log_bound_addresses(controller: GoveeController) -> None:
    """Log the addresses and networks the controller is bound to."""

    _LOGGER.debug(
        "Listening on port %d: %s",
        CONF_LISTENING_PORT_DEFAULT,
        ", ".join(
            f"{address} ({network})" if network else f"{address} (no network mask)"
            for address, network in zip(
                controller.listening_addresses, controller.networks, strict=True
            )
        ),
    )

    # The library already warns per failed bind; keep this at debug for the full picture.
    for address, error in controller.bind_failures:
        _LOGGER.debug("Not listening on %s: %s", address, error.strerror or error)


async def async_cleanup_controller(controller: GoveeController) -> None:
    """Close the controller's sockets and wait for the listening port to be released."""

    cleanup_complete = controller.cleanup(timeout=CLEANUP_TIMEOUT)
    try:
        async with asyncio.timeout(CLEANUP_WAIT_TIMEOUT):
            await cleanup_complete.wait()
    except TimeoutError:
        _LOGGER.warning(
            "Timed out waiting for port %d to be released", CONF_LISTENING_PORT_DEFAULT
        )


class CasaLopesGoveeController(GoveeController):
    """Controller that also keeps the firmware details from the scan reply."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Initialize the controller."""
        super().__init__(*args, **kwargs)
        self.scan_info: dict[str, dict[str, str]] = {}
        self._status_waiters: dict[str, list[asyncio.Future[State]]] = {}
        # When the last status request went to each light, and how long its
        # recent replies took, in milliseconds.
        self._status_sent: dict[str, float] = {}
        self.response_ms: dict[str, deque[float]] = {}

    @override
    def _send_update_message(self, device: GoveeDevice) -> None:
        self._status_sent[device.fingerprint] = time.monotonic()
        super()._send_update_message(device)

    @override
    async def _handle_status_update_response(self, message, addr, protocol) -> None:
        await super()._handle_status_update_response(message, addr, protocol)
        # Hand the state the light itself reported to whoever asked for it. The
        # device object cannot be used for this: it also holds assumed state.
        if device := self.get_device_by_ip(addr[0]):
            if (sent := self._status_sent.pop(device.fingerprint, None)) is not None:
                self.response_ms.setdefault(
                    device.fingerprint, deque(maxlen=RESPONSE_SAMPLES)
                ).append((time.monotonic() - sent) * 1000)
            state: State = {
                FIELD_ON: message.is_on,
                FIELD_BRIGHTNESS: message.brightness,
                FIELD_RGB: tuple(message.color),
                FIELD_KELVIN: message.color_temperature,
            }
            for waiter in self._status_waiters.pop(device.fingerprint, []):
                if not waiter.done():
                    waiter.set_result(state)

    async def async_read_status(
        self, device: GoveeDevice, timeout: float
    ) -> State | None:
        """Ask one light for its status; return what it reports, or None."""

        waiter: asyncio.Future[State] = self._loop.create_future()
        self._status_waiters.setdefault(device.fingerprint, []).append(waiter)
        self._send_update_message(device)
        try:
            async with asyncio.timeout(timeout):
                return await waiter
        except TimeoutError:
            return None
        finally:
            waiters = self._status_waiters.get(device.fingerprint, [])
            if waiter in waiters:
                waiters.remove(waiter)

    @override
    async def _handle_scan_response(self, message, addr, protocol) -> None:
        # Record before the library handles the reply, so the details are
        # already there when the discovery callback creates the entities.
        if fingerprint := message.device:
            self.scan_info[fingerprint] = {
                key: str(value)
                for key in SCAN_INFO_KEYS
                if (value := message.data.get(key))
            }
        await super()._handle_scan_response(message, addr, protocol)


class GoveeLocalApiCoordinator(DataUpdateCoordinator[list[GoveeDevice]]):
    """Govee light local coordinator."""

    config_entry: GoveeLocalConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: GoveeLocalConfigEntry,
        listening_addresses: list[str],
    ) -> None:
        """Initialize my coordinator."""
        super().__init__(
            hass=hass,
            logger=_LOGGER,
            config_entry=config_entry,
            name="GoveeLightLocalApi",
            update_interval=SCAN_INTERVAL,
        )

        self._controller = CasaLopesGoveeController(
            loop=hass.loop,
            logger=_LOGGER,
            listening_addresses=listening_addresses,
            broadcast_address=CONF_MULTICAST_ADDRESS_DEFAULT,
            broadcast_port=CONF_TARGET_PORT_DEFAULT,
            listening_port=CONF_LISTENING_PORT_DEFAULT,
            discovery_enabled=True,
            discovery_interval=CONF_DISCOVERY_INTERVAL_DEFAULT,
            update_enabled=False,
        )
        self._rebind_lock = asyncio.Lock()
        self._discovery_listeners: list[Callable[[GoveeDevice], None]] = []
        self._controller.set_device_discovered_callback(self._async_device_discovered)
        # Default transition seconds per device fingerprint, set by the number
        # entities and read by the light.
        self._transition_defaults: dict[str, dict[str, float]] = {}
        # Last state each light reported over Bluetooth, used while it is off Wi-Fi.
        self._bluetooth_state: dict[str, dict[str, bool | int]] = {}
        self._bluetooth_locks: dict[str, asyncio.Lock] = {}
        # Every light seen before is scanned at its own address from the start.
        self._known_ips: dict[str, str] = dict(config_entry.data.get(CONF_DEVICES, {}))
        for ip in self._known_ips.values():
            self._controller.add_device_to_discovery_queue(ip)
        self._confirmer = CommandConfirmer(
            self._controller.async_read_status, self._async_resend
        )
        self._confirm_tasks: dict[str, asyncio.Task[None]] = {}
        # Brightness percent a light is set to when switched on (0 = leave it),
        # set by the number entity and read by the light.
        self._turn_on_brightness: dict[str, int] = {}
        # Scene each light was last put in through Home Assistant.
        self._active_scene: dict[str, str | None] = {}

    async def start(self) -> None:
        """Start the Govee coordinator."""

        # Home Assistant enumerates adapters once at startup, so an address can
        # be stale by the time we bind it. Keep the adapters that do bind.
        await self._controller.start(require_all=False)
        self._controller.send_update_message()
        log_bound_addresses(self._controller)

    @callback
    def async_add_discovery_listener(
        self, listener: Callable[[GoveeDevice], None]
    ) -> None:
        """Call the listener for every Govee device discovered from now on."""

        self._discovery_listeners.append(listener)

    @callback
    def _async_device_discovered(self, device: GoveeDevice, is_new: bool) -> bool:
        """Tell every platform about a new device; always accept the device."""

        if self._known_ips.get(device.fingerprint) != device.ip:
            self._known_ips[device.fingerprint] = device.ip
            self.hass.config_entries.async_update_entry(
                self.config_entry,
                data={**self.config_entry.data, CONF_DEVICES: dict(self._known_ips)},
            )
        if is_new:
            # Queued before the library registers it, so it is scanned directly
            # from now on, not only after the next restart.
            self._controller.add_device_to_discovery_queue(device.ip)
            for listener in self._discovery_listeners:
                listener(device)
            # Ask for status once the library has registered the device, so the
            # entity does not sit at a default "off" until the next poll.
            self._async_request_status_soon()
        return True

    @callback
    def _async_request_status_soon(self) -> None:
        """Ask every known light for its status over the LAN, shortly."""

        @callback
        def _request() -> None:
            if self._controller.protocols:
                self._controller.send_update_message()

        self.hass.loop.call_later(STATUS_REQUEST_DELAY, _request)

    def lan_reachable(self, device: GoveeDevice) -> bool:
        """Return True if the light answered on the LAN recently."""

        return dt_util.utcnow() - device.lastseen < DEVICE_TIMEOUT

    def bluetooth_present(self, device: GoveeDevice) -> bool:
        """Return True if a Bluetooth adapter or proxy currently hears the light."""

        return ble.async_present(self.hass, device.fingerprint)

    def bluetooth_controllable(self, device: GoveeDevice) -> bool:
        """Return True if the light is heard over Bluetooth and its model obeys it."""

        return device.sku in BLUETOOTH_CONTROL_MODELS and self.bluetooth_present(
            device
        )

    def connection(self, device: GoveeDevice) -> str:
        """Return how the light is reached right now."""

        if self.lan_reachable(device):
            return CONNECTION_WIFI
        if self.bluetooth_present(device):
            return CONNECTION_BLUETOOTH
        return CONNECTION_OFFLINE

    def is_on(self, device: GoveeDevice) -> bool:
        """Return the power state, from the LAN or the last Bluetooth report."""

        if self.lan_reachable(device):
            return device.on
        return bool(self._bluetooth_state.get(device.fingerprint, {}).get("on", device.on))

    def brightness_pct(self, device: GoveeDevice) -> int:
        """Return the brightness percent, from the LAN or the last Bluetooth report."""

        if self.lan_reachable(device):
            return device.brightness
        return int(
            self._bluetooth_state.get(device.fingerprint, {}).get(
                "brightness", device.brightness
            )
        )

    async def async_bluetooth_send(
        self, device: GoveeDevice, frames: list[bytes], assumed: dict[str, bool | int]
    ) -> None:
        """Send frames over Bluetooth and keep the state the light reports back."""

        lock = self._bluetooth_locks.setdefault(device.fingerprint, asyncio.Lock())
        async with lock:
            reported = await ble.async_send(
                self.hass, device.fingerprint, f"Govee {device.sku}", frames
            )
        state = self._bluetooth_state.setdefault(device.fingerprint, {})
        state.update(assumed)
        state.update(reported)
        if self.lan_reachable(device):
            self._async_request_status_soon()
        self.async_update_listeners()

    async def async_bluetooth_power(self, device: GoveeDevice, on: bool) -> None:
        """Switch a light over Bluetooth, whatever its Wi-Fi state."""

        await self.async_bluetooth_send(device, [ble.power_frame(on)], {"on": on})

    def _require_lan(self, device: GoveeDevice, what: str) -> None:
        """Refuse commands that only exist on the LAN while a light is off Wi-Fi."""

        if not self.lan_reachable(device):
            raise HomeAssistantError(
                f"Govee {device.sku} is off Wi-Fi; {what} is not available over Bluetooth"
            )

    def last_seen(self, device: GoveeDevice) -> datetime:
        """Return when the light last answered, to the minute.

        Whole minutes keep a healthy light from writing a new state every poll.
        """

        return device.lastseen.replace(second=0, microsecond=0)

    def response_time_ms(self, device: GoveeDevice) -> int | None:
        """Return the median of the light's recent status reply times, to 10 ms."""

        samples = self._controller.response_ms.get(device.fingerprint)
        if not samples:
            return None
        return int(round(median(samples) / 10.0) * 10)

    def commands_resent(self, device: GoveeDevice) -> int:
        """Return how many times a command to the light had to be sent again."""

        return self._confirmer.resends.get(device.fingerprint, 0)

    def turn_on_brightness(self, device: GoveeDevice) -> int:
        """Return the brightness percent the light comes on at; 0 leaves it alone."""

        return self._turn_on_brightness.get(device.fingerprint, 0)

    def set_turn_on_brightness(self, device: GoveeDevice, percent: int) -> None:
        """Store the brightness percent the light comes on at."""

        self._turn_on_brightness[device.fingerprint] = percent

    def active_scene(self, device: GoveeDevice) -> str | None:
        """Return the scene the light was last put in through Home Assistant."""

        return self._active_scene.get(device.fingerprint)

    @callback
    def async_set_active_scene(self, device: GoveeDevice, scene: str | None) -> None:
        """Record the light's scene and tell the entities that show it."""

        if self._active_scene.get(device.fingerprint) != scene:
            self._active_scene[device.fingerprint] = scene
            self.async_update_listeners()

    async def async_refresh_status(self, device: GoveeDevice) -> None:
        """Ask one light for its status now."""

        if await self._controller.async_read_status(device, REFRESH_TIMEOUT) is None:
            raise HomeAssistantError(f"Govee {device.sku} at {device.ip} did not answer")
        self.async_update_listeners()

    async def async_identify(self, device: GoveeDevice) -> None:
        """Blink the light, then leave it in the state it started in."""

        self._require_lan(device, "identify")
        was_on = device.on
        for _ in range(IDENTIFY_BLINKS):
            await (device.turn_off() if was_on else device.turn_on())
            await asyncio.sleep(IDENTIFY_INTERVAL)
            await (device.turn_on() if was_on else device.turn_off())
            await asyncio.sleep(IDENTIFY_INTERVAL)
        # The last switch goes through the confirmed path.
        if was_on:
            await self.turn_on(device)
        else:
            await self.turn_off(device)

    def scan_info(self, device: GoveeDevice) -> dict[str, str]:
        """Return the firmware details the device reported in its scan reply."""

        return self._controller.scan_info.get(device.fingerprint, {})

    def default_transition(self, device: GoveeDevice, direction: str) -> float:
        """Return the default on or off transition in seconds for a device."""

        return self._transition_defaults.get(device.fingerprint, {}).get(direction, 0.0)

    def set_default_transition(
        self, device: GoveeDevice, direction: str, seconds: float
    ) -> None:
        """Store the default on or off transition for a device."""

        if direction not in (TRANSITION_ON, TRANSITION_OFF):
            raise ValueError(f"Unknown transition direction: {direction}")
        self._transition_defaults.setdefault(device.fingerprint, {})[direction] = seconds

    async def async_cleanup(self) -> None:
        """Stop the controller and wait for its sockets to close."""

        # Wait for a running rebind, so cleanup() does not race a bind in flight.
        await self.async_wait_rebind()
        await async_cleanup_controller(self._controller)

    # Transport rule for every command: the LAN, except for a light that has
    # not answered on the LAN within DEVICE_TIMEOUT and is one of the models
    # that obey Bluetooth. Every LAN command is then confirmed against the
    # status the light reports and sent again if the light did not act on it.

    def _over_bluetooth(self, device: GoveeDevice) -> bool:
        """Return True if a command to this light goes over Bluetooth."""

        return not self.lan_reachable(device) and self.bluetooth_controllable(device)

    @callback
    def _async_confirm_soon(self, device: GoveeDevice) -> None:
        """Start confirming a light's commands, unless that is already running."""

        task = self._confirm_tasks.get(device.fingerprint)
        if task is not None and not task.done():
            return
        self._confirm_tasks[device.fingerprint] = (
            self.config_entry.async_create_background_task(
                self.hass,
                self._async_confirm(device),
                name=f"Casa Lopes Govee confirm {device.fingerprint}",
            )
        )

    async def _async_confirm(self, device: GoveeDevice) -> None:
        """Confirm a light's commands in the background; nothing waits on this."""

        await self._confirmer.async_run(
            device.fingerprint, device, f"Govee {device.sku} at {device.ip}"
        )
        # The device object now holds what the light reported.
        self.async_update_listeners()

    async def _async_resend(self, device: GoveeDevice, missing: State) -> None:
        """Send again the commands a light did not confirm."""

        if FIELD_BRIGHTNESS in missing:
            await device.set_brightness(missing[FIELD_BRIGHTNESS])
        if FIELD_RGB in missing:
            await device.set_rgb_color(*missing[FIELD_RGB])
        if FIELD_KELVIN in missing:
            await device.set_temperature(missing[FIELD_KELVIN])
        if FIELD_ON in missing:
            if missing[FIELD_ON]:
                await device.turn_on()
            else:
                await device.turn_off()

    async def turn_on(self, device: GoveeDevice) -> None:
        """Turn on the light."""
        if self._over_bluetooth(device):
            await self.async_bluetooth_power(device, True)
            return
        await device.turn_on()
        self._confirmer.expect(device.fingerprint, **{FIELD_ON: True})
        self._async_confirm_soon(device)

    async def turn_off(self, device: GoveeDevice) -> None:
        """Turn off the light."""
        if self._over_bluetooth(device):
            await self.async_bluetooth_power(device, False)
            return
        await device.turn_off()
        # Only the power state is checked on an off light: sending brightness
        # or color to it again would switch it back on.
        self._confirmer.forget(
            device.fingerprint, FIELD_BRIGHTNESS, FIELD_RGB, FIELD_KELVIN
        )
        self._confirmer.expect(device.fingerprint, **{FIELD_ON: False})
        self._async_confirm_soon(device)

    async def set_brightness(
        self, device: GoveeDevice, brightness: int, *, confirm: bool = True
    ) -> None:
        """Set light brightness; the steps inside a fade are sent unconfirmed."""
        if self._over_bluetooth(device):
            await self.async_bluetooth_send(
                device, [ble.brightness_frame(brightness)], {"brightness": brightness}
            )
            return
        await device.set_brightness(brightness)
        if not confirm:
            self._confirmer.forget(device.fingerprint, FIELD_BRIGHTNESS)
            return
        self._confirmer.expect(device.fingerprint, **{FIELD_BRIGHTNESS: brightness})
        self._async_confirm_soon(device)

    async def set_rgb_color(
        self, device: GoveeDevice, red: int, green: int, blue: int
    ) -> None:
        """Set light RGB color."""
        self._require_lan(device, "color")
        await device.set_rgb_color(red, green, blue)
        if device.sku in COLOR_READBACK_MODELS:
            self._confirmer.expect(device.fingerprint, **{FIELD_RGB: (red, green, blue)})
            self._async_confirm_soon(device)

    async def set_temperature(self, device: GoveeDevice, temperature: int) -> None:
        """Set light color in kelvin."""
        self._require_lan(device, "color temperature")
        await device.set_temperature(temperature)
        if device.sku in COLOR_READBACK_MODELS:
            self._confirmer.expect(device.fingerprint, **{FIELD_KELVIN: temperature})
            self._async_confirm_soon(device)

    async def set_scene(self, device: GoveeDevice, scene: str) -> None:
        """Set light scene."""
        self._require_lan(device, "scenes")
        await device.set_scene(scene)
        # A scene drives the colors itself; an earlier color must not be re-sent.
        self._confirmer.forget(device.fingerprint, FIELD_RGB, FIELD_KELVIN)

    @property
    def devices(self) -> list[GoveeDevice]:
        """Return a list of discovered Govee devices."""

        return self._controller.devices

    async def async_rebind_failed_addresses(self, _now: datetime) -> None:
        """Retry the addresses that did not bind."""
        async with self._rebind_lock:
            # Losing every endpoint is handled by the update, which reloads the entry.
            if not self._controller.bind_failures or not self._controller.protocols:
                return
            if await self._controller.rebind_failed():
                log_bound_addresses(self._controller)

    async def async_wait_rebind(self) -> None:
        """Wait for an in-flight rebind to finish."""
        async with self._rebind_lock:
            pass

    @override
    async def _async_update_data(self) -> list[GoveeDevice]:
        # A controller that lost every endpoint stays inoperative until restarted.
        if not self._controller.protocols:
            self.hass.config_entries.async_schedule_reload(self.config_entry.entry_id)
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="no_live_endpoints"
            )
        self._controller.send_update_message()
        return self.devices
