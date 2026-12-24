"""A Govee meat thermometer, read from its Bluetooth broadcasts.

Nothing is connected and nothing is sent. The thermometer broadcasts its
readings on its own; this listens through Home Assistant's Bluetooth adapters
and proxies, so it takes no connection slot.

Frame of the six-probe H5055 as captured from a real unit on 2026-12-17 (the 20
bytes of manufacturer data; Home Assistant's own Govee decoder expects an older
layout and reads this one as nonsense):

    dd 41 00 01 01 | e4 | 3f | 00 | 01f4 ffff ffff | 0b54 ffff ffff
    header           |    |         first probe      second probe
                     |    pair: top two bits say which two probes follow
                     battery percent in the low 7 bits

Each probe is three big-endian 16-bit values: temperature in hundredths of a
degree Celsius, then two alarm limits. ``ffff`` means no value: for the
temperature, no probe in that socket. The frames rotate through the three
pairs every few seconds.

Confirmed on the real unit: battery (100), pair 0 = probes 1 and 2 and their
order (ice water and a warm hand), temperatures at room level. Taken from the
older H5055 layout and not yet confirmed: pair 1 = probes 3 and 4, pair 2 =
probes 5 and 6. The alarm limits were never seen set and are not decoded.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import logging
import struct

from homeassistant.components import bluetooth
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import (
    async_call_later,
    async_track_time_interval,
)
from homeassistant.util import dt as dt_util

from .cook import Cook

_LOGGER = logging.getLogger(__name__)

# Models read this way, and how many probes each has.
THERMOMETER_PROBES = {"H5055": 6}

FRAME_LENGTH = 20
# Top two bits of the pair byte -> the two probes the frame carries.
PROBE_PAIRS = {0x00: (1, 2), 0x40: (3, 4), 0x80: (5, 6)}
NO_VALUE = 0xFFFF
# With all probes in, each pair comes round about every 5 seconds. After this
# long with no broadcast at all, the readings are no longer current.
STALE_AFTER = timedelta(seconds=90)
# The cook clock moves on even while nothing is heard.
CLOCK_TICK = timedelta(seconds=60)

_PROBES = struct.Struct(">HHHHHH")


@dataclass(frozen=True)
class ThermometerFrame:
    """What one broadcast says."""

    battery: int
    # Probe number -> degrees Celsius, or None for an empty socket.
    temperatures: dict[int, float | None]


def decode_frame(payload: bytes) -> ThermometerFrame | None:
    """Decode one H5055 broadcast; None when it is not one."""
    if len(payload) != FRAME_LENGTH:
        return None
    pair = PROBE_PAIRS.get(payload[6] & 0xC0)
    if pair is None:
        return None
    first, _, _, second, _, _ = _PROBES.unpack(payload[8:20])
    return ThermometerFrame(
        battery=payload[5] & 0x7F,
        temperatures={
            pair[0]: _celsius(first),
            pair[1]: _celsius(second),
        },
    )


def _celsius(raw: int) -> float | None:
    if raw == NO_VALUE:
        return None
    if raw >= 0x8000:
        raw -= 0x10000
    return raw / 100


@dataclass
class GoveeThermometer:
    """One thermometer: who it is, and the last readings it broadcast."""

    address: str
    sku: str
    battery: int | None = None
    temperatures: dict[int, float | None] = field(default_factory=dict)
    last_seen: datetime | None = None
    # False until a broadcast arrives, and again after STALE_AFTER of silence.
    current: bool = False

    @property
    def probes(self) -> range:
        """Return the probe numbers of this model."""
        return range(1, THERMOMETER_PROBES[self.sku] + 1)

    def temperature(self, probe: int) -> float | None:
        """Return a probe's reading in Celsius; None when empty or not current."""
        if not self.current:
            return None
        return self.temperatures.get(probe)


class ThermometerListener:
    """Keeps a thermometer's readings up to date from its broadcasts."""

    def __init__(self, hass: HomeAssistant, thermometer: GoveeThermometer) -> None:
        """Initialize; nothing is heard until ``start``."""
        self.thermometer = thermometer
        self.cook = Cook(thermometer)
        self._hass = hass
        self._listeners: list[CALLBACK_TYPE] = []
        self._stop_listening: CALLBACK_TYPE | None = None
        self._cancel_stale: CALLBACK_TYPE | None = None
        self._stop_clock: CALLBACK_TYPE | None = None

    @callback
    def async_add_listener(self, update: CALLBACK_TYPE) -> Callable[[], None]:
        """Call ``update`` whenever the readings change; returns the remover."""
        self._listeners.append(update)
        return lambda: self._listeners.remove(update)

    @callback
    def start(self) -> None:
        """Start hearing the thermometer's broadcasts."""
        self._stop_listening = bluetooth.async_register_callback(
            self._hass,
            self._async_heard,
            bluetooth.BluetoothCallbackMatcher(
                address=self.thermometer.address, connectable=False
            ),
            bluetooth.BluetoothScanningMode.PASSIVE,
        )
        self._stop_clock = async_track_time_interval(
            self._hass, self._async_clock_tick, CLOCK_TICK
        )

    @callback
    def stop(self) -> None:
        """Stop listening."""
        if self._stop_listening is not None:
            self._stop_listening()
            self._stop_listening = None
        if self._cancel_stale is not None:
            self._cancel_stale()
            self._cancel_stale = None
        if self._stop_clock is not None:
            self._stop_clock()
            self._stop_clock = None

    @callback
    def _async_clock_tick(self, _now: datetime) -> None:
        self.async_tell()

    @callback
    def _async_heard(
        self,
        service_info: bluetooth.BluetoothServiceInfoBleak,
        change: bluetooth.BluetoothChange,
    ) -> None:
        for payload in service_info.manufacturer_data.values():
            frame = decode_frame(payload)
            if frame is not None:
                self.async_apply(frame)
                return
        _LOGGER.debug(
            "Broadcast from %s is not a known thermometer frame: %s",
            self.thermometer.sku,
            {k: v.hex() for k, v in service_info.manufacturer_data.items()},
        )

    @callback
    def async_apply(self, frame: ThermometerFrame) -> None:
        """Take one decoded broadcast in and tell the entities."""
        thermometer = self.thermometer
        thermometer.battery = frame.battery
        thermometer.temperatures.update(frame.temperatures)
        thermometer.last_seen = dt_util.utcnow().replace(second=0, microsecond=0)
        thermometer.current = True
        self.cook.sample()
        if self._cancel_stale is not None:
            self._cancel_stale()
        self._cancel_stale = async_call_later(
            self._hass, STALE_AFTER, self._async_went_silent
        )
        self.async_tell()

    @callback
    def _async_went_silent(self, _now: datetime) -> None:
        self._cancel_stale = None
        self.thermometer.current = False
        self.thermometer.temperatures.clear()
        _LOGGER.warning(
            "Govee %s thermometer has not broadcast for %d seconds",
            self.thermometer.sku,
            STALE_AFTER.total_seconds(),
        )
        self.async_tell()

    @callback
    def async_tell(self) -> None:
        """Tell the entities that something changed."""
        for update in list(self._listeners):
            update()
