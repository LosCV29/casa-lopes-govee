"""A held Bluetooth connection to one Govee light.

The connection is opened once and kept open. Commands are single writes on the
open link, and the light is asked for its state every heartbeat, so a change
made in the Govee app shows up here within a few seconds. When the link drops,
the session opens it again on its own.

Every command is checked by reading the state back from the light. A light that
does not report the new state makes the command raise.
"""

import asyncio
from collections.abc import Callable
import contextlib
from dataclasses import dataclass
from datetime import datetime
import logging
import time

from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from . import ble
from .effects import Effect
from .const import (
    BLUETOOTH_COLOR_LAYOUTS,
    BLUETOOTH_ENCRYPTED_MODELS,
    SEGMENT_MASKS,
)

_LOGGER = logging.getLogger(__name__)

# Seconds between heartbeats. The Govee app sends one every 2 seconds.
HEARTBEAT_INTERVAL = 2.0
# A link with no frame from the light for this long is treated as dead.
SILENCE_LIMIT = 10.0
# Seconds to wait for the light to report the state a command asked for.
CONFIRM_WAIT = 2.0
# Pause after each write; the light drops frames written back to back.
WRITE_GAP = 0.05
# Seconds between attempts to open the link: first, and longest.
RECONNECT_MIN = 2.0
RECONNECT_MAX = 30.0

FIELD_ON = "on"
FIELD_BRIGHTNESS = "brightness"


@dataclass
class GoveeLight:
    """One light: who it is, and the last state it reported over Bluetooth."""

    fingerprint: str
    sku: str
    on: bool | None = None
    # Brightness in percent, 1 to 100.
    brightness: int | None = None
    # Color last set from here. The light is not asked for it, so a change made
    # in the Govee app does not show. Exactly one of the two is set, or neither.
    rgb: tuple[int, int, int] | None = None
    kelvin: int | None = None
    # Effect last started from here; cleared when a color is set from here.
    effect: str | None = None
    firmware: str | None = None
    last_seen: datetime | None = None
    connected: bool = False

    @property
    def address(self) -> str:
        """Bluetooth address: the last 6 bytes of the light's id."""
        return ble.ble_address(self.fingerprint)

    @property
    def encrypted(self) -> bool:
        """True if this model wants every frame sealed with a session key."""
        return self.sku in BLUETOOTH_ENCRYPTED_MODELS

    @property
    def color_layout(self) -> str | None:
        """How this model wants color frames laid out; None if it takes none."""
        return BLUETOOTH_COLOR_LAYOUTS.get(self.sku)

    @property
    def name(self) -> str:
        """Name used in logs and errors."""
        return f"Govee {self.sku} ({self.address})"


class LightSession:
    """Keeps the Bluetooth link to one light open and speaks its protocol."""

    def __init__(
        self, hass: HomeAssistant, light: GoveeLight, on_change: Callable[[], None]
    ) -> None:
        """Initialize; nothing is connected until the session is started."""
        self._hass = hass
        self.light = light
        self._on_change = on_change
        self._client: BleakClientWithServiceCache | None = None
        self._key: bytes | None = None
        self._handshake_frames: asyncio.Queue[bytes] | None = None
        self._lost = asyncio.Event()
        self._frame_seen = asyncio.Event()
        self._power_known = asyncio.Event()
        self._acknowledged: asyncio.Queue[int] = asyncio.Queue()
        self._data_taken = asyncio.Event()
        self._write_lock = asyncio.Lock()
        self._last_frame = 0.0
        self._task: asyncio.Task[None] | None = None

    # -- lifecycle ---------------------------------------------------------

    def start(self, create_task: Callable[..., asyncio.Task[None]]) -> None:
        """Start keeping the link open, as a background task."""
        self._task = create_task(
            self._hass,
            self._async_run(),
            name=f"Casa Lopes Govee session {self.light.address}",
        )

    async def async_stop(self) -> None:
        """Close the link and stop reopening it."""
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def _async_run(self) -> None:
        delay = RECONNECT_MIN
        while True:
            try:
                await self._async_hold_link()
                delay = RECONNECT_MIN
            except (BleakError, TimeoutError, HomeAssistantError) as err:
                _LOGGER.debug("%s: link not held: %s", self.light.name, err)
            await asyncio.sleep(delay)
            delay = min(delay * 2, RECONNECT_MAX)

    async def _async_hold_link(self) -> None:
        """Open the link, then hold it until it drops. Returns only if it was up."""
        light = self.light
        device = bluetooth.async_ble_device_from_address(
            self._hass, light.address, connectable=True
        )
        if device is None:
            raise HomeAssistantError("not heard by any Bluetooth adapter or proxy")

        self._lost = asyncio.Event()
        client = await establish_connection(
            BleakClientWithServiceCache,
            device,
            light.name,
            disconnected_callback=lambda _client: self._lost.set(),
            max_attempts=2,
        )
        try:
            self._key = None
            self._handshake_frames = asyncio.Queue()
            await client.start_notify(ble.NOTIFY_UUID, self._handle_notification)
            if light.encrypted:
                self._key = await ble.async_handshake(
                    client, self._handshake_frames, light.name
                )
            self._handshake_frames = None
            self._client = client
            self._last_frame = time.monotonic()
            self._power_known.clear()
            for query in (ble.QUERY_POWER, ble.QUERY_BRIGHTNESS, ble.QUERY_FIRMWARE):
                await self._async_write(query)
            # The light counts as connected once it has reported its power, so
            # an entity goes from unavailable straight to its real state.
            async with asyncio.timeout(CONFIRM_WAIT):
                await self._power_known.wait()
            self._set_connected(True)
            _LOGGER.info("%s: Bluetooth link is up", light.name)
            await self._async_heartbeat()
        finally:
            self._client = None
            self._key = None
            self._handshake_frames = None
            was_connected = light.connected
            self._set_connected(False)
            if was_connected:
                _LOGGER.warning("%s: Bluetooth link dropped", light.name)
            with contextlib.suppress(BleakError, TimeoutError):
                await client.disconnect()

    async def _async_heartbeat(self) -> None:
        """Ask for the state every heartbeat until the link drops or goes silent."""
        beat = 0
        while True:
            try:
                async with asyncio.timeout(HEARTBEAT_INTERVAL):
                    await self._lost.wait()
                return
            except TimeoutError:
                pass
            if time.monotonic() - self._last_frame > SILENCE_LIMIT:
                raise HomeAssistantError("the light stopped answering")
            beat += 1
            await self._async_write(
                ble.QUERY_POWER if beat % 2 else ble.QUERY_BRIGHTNESS
            )

    # -- frames in ---------------------------------------------------------

    def _handle_notification(self, _sender: object, data: bytearray) -> None:
        frame = bytes(data)
        if self._handshake_frames is not None:
            self._handshake_frames.put_nowait(frame)
            return
        if self._key is not None:
            if len(frame) != 20:
                return
            frame = ble.unseal(self._key, frame)
        if not ble.checksum_ok(frame):
            return
        self._last_frame = time.monotonic()
        light = self.light
        before = (light.on, light.brightness, light.firmware, light.last_seen)
        for field, value in ble.parse_state([frame]).items():
            setattr(light, field, value)
            if field == FIELD_ON:
                self._power_known.set()
        if (command := ble.acknowledged(frame)) is not None:
            self._acknowledged.put_nowait(command)
        if ble.data_taken(frame):
            self._data_taken.set()
        if firmware := ble.parse_firmware(frame):
            light.firmware = firmware
        # To the minute, so a healthy light does not write a new state every beat.
        light.last_seen = dt_util.utcnow().replace(second=0, microsecond=0)
        self._frame_seen.set()
        if before != (light.on, light.brightness, light.firmware, light.last_seen):
            self._on_change()

    def _set_connected(self, connected: bool) -> None:
        if self.light.connected != connected:
            self.light.connected = connected
            self._on_change()

    # -- frames out --------------------------------------------------------

    async def _async_write(self, *frames: bytes) -> None:
        """Write frames one after another; no other write gets in between."""
        client = self._client
        if client is None:
            raise HomeAssistantError(
                f"{self.light.name} is not connected over Bluetooth"
            )
        async with self._write_lock:
            for frame in frames:
                try:
                    await client.write_gatt_char(
                        ble.WRITE_UUID,
                        ble.seal(self._key, frame) if self._key else frame,
                        response=False,
                    )
                except (BleakError, TimeoutError) as err:
                    self._lost.set()
                    raise HomeAssistantError(
                        f"Bluetooth write to {self.light.name} failed: {err}"
                    ) from err
                await asyncio.sleep(WRITE_GAP)

    async def async_query(self) -> None:
        """Ask the light for its power and brightness now and wait for an answer."""
        self._frame_seen.clear()
        await self._async_write(ble.QUERY_POWER)
        await self._async_write(ble.QUERY_BRIGHTNESS)
        try:
            async with asyncio.timeout(CONFIRM_WAIT):
                await self._frame_seen.wait()
        except TimeoutError as err:
            raise HomeAssistantError(f"{self.light.name} did not answer") from err

    async def async_set(
        self, field: str, value: bool | int, *, confirm: bool = True
    ) -> None:
        """Send a power or brightness command and check the light took it.

        The check is a read of the same value back from the light. With
        ``confirm`` off the command is only written; that is for the steps
        inside a fade, where the next step follows at once.
        """
        if field == FIELD_ON:
            command, query = ble.power_frame(bool(value)), ble.QUERY_POWER
        elif field == FIELD_BRIGHTNESS:
            command, query = ble.brightness_frame(int(value)), ble.QUERY_BRIGHTNESS
        else:
            raise ValueError(f"Unknown field: {field}")

        await self._async_write(command)
        if not confirm:
            setattr(self.light, field, value)
            self._on_change()
            return

        deadline = time.monotonic() + CONFIRM_WAIT
        while True:
            self._frame_seen.clear()
            await self._async_write(query)
            if getattr(self.light, field) == value:
                return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise HomeAssistantError(
                    f"{self.light.name} did not confirm {field} = {value}; "
                    f"it reports {getattr(self.light, field)}"
                )
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(min(remaining, 0.3)):
                    await self._frame_seen.wait()
            if getattr(self.light, field) == value:
                return

    async def async_set_color(
        self, rgb: tuple[int, int, int], kelvin: int | None = None
    ) -> None:
        """Set a color, or a white of ``kelvin`` that looks like ``rgb``.

        The light does not report its color, so the check is its
        acknowledgement of the command. No acknowledgement raises.
        """
        layout = self.light.color_layout
        if layout is None:
            raise HomeAssistantError(f"{self.light.name} does not take color commands")
        command = ble.color_frame(
            layout, rgb, kelvin or 0, SEGMENT_MASKS.get(self.light.sku, 0)
        )
        await self._async_acknowledged(command, "the color command")
        self.light.rgb = None if kelvin else rgb
        self.light.kelvin = kelvin
        self.light.effect = None
        self._on_change()

    async def async_play_effect(self, effect: Effect) -> None:
        """Hand the light an effect's data, then start the effect.

        The light does not report what it is playing, so the checks are its
        answers: one that it has the data, one to the play command. A missing
        answer raises.
        """
        writes = ble.effect_writes(effect.data)
        if writes:
            self._data_taken.clear()
            await self._async_write(*writes)
            try:
                async with asyncio.timeout(CONFIRM_WAIT):
                    await self._data_taken.wait()
            except TimeoutError as err:
                longest = max(len(write) for write in writes)
                raise HomeAssistantError(
                    f"{self.light.name} did not take the data of {effect.name} "
                    f"(longest write {longest} bytes; the Bluetooth link "
                    f"carries {self._write_room()})"
                ) from err
        await self._async_acknowledged(
            ble.DIY_FRAME if effect.code is None else ble.scene_frame(effect.code),
            f"the command to play {effect.name}",
        )
        self.light.effect = effect.name
        self.light.rgb = None
        self.light.kelvin = None
        self._on_change()

    def _write_room(self) -> str:
        """Bytes one write can carry on this link, for an error message."""
        try:
            return f"{self._client.mtu_size - 3} bytes"
        except (AttributeError, TypeError, BleakError):
            return "an unknown number of bytes"

    async def _async_acknowledged(self, command: bytes, what: str) -> None:
        """Write a command and wait for the light's ``33 <command>`` answer."""
        while not self._acknowledged.empty():
            self._acknowledged.get_nowait()
        await self._async_write(command)
        try:
            async with asyncio.timeout(CONFIRM_WAIT):
                while await self._acknowledged.get() != command[1]:
                    pass
        except TimeoutError as err:
            raise HomeAssistantError(
                f"{self.light.name} did not acknowledge {what}"
            ) from err
