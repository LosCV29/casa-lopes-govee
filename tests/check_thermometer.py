"""Offline check of the thermometer decoder and its sensors.

Run with a Python that has Home Assistant installed:

    python tests/check_thermometer.py <folder that contains casa_lopes_govee>

The frames are real broadcasts captured from an H5055 on 2026-12-17. Nothing is
heard or sent over Bluetooth here.
"""

import asyncio
import sys
import tempfile

sys.path.insert(0, sys.argv[1])

from homeassistant.core import HomeAssistant  # noqa: E402

from casa_lopes_govee import sensor  # noqa: E402
from casa_lopes_govee.thermometer import (  # noqa: E402
    GoveeThermometer,
    ThermometerListener,
    decode_frame,
)

# No probe plugged in.
EMPTY = bytes.fromhex("dd41000101e40800ffffffffffffffffffffffff")
# All six in at room temperature: the three pairs.
PAIR_0 = bytes.fromhex("dd41000101e43f000960ffffffff0960ffffffff")
PAIR_1 = bytes.fromhex("dd41000101e47f000960ffffffff08fcffffffff")
PAIR_2 = bytes.fromhex("dd41000101e4bf0008fcffffffff08fcffffffff")
# Probe 1 in ice water, probe 2 held in a hand.
ICE_HAND = bytes.fromhex("dd41000101e43f0001f4ffffffff0bb8ffffffff")


async def main() -> None:
    # 1. Decoder against the captured frames.
    frame = decode_frame(PAIR_0)
    assert frame.battery == 100, frame
    assert frame.temperatures == {1: 24.0, 2: 24.0}, frame
    assert decode_frame(PAIR_1).temperatures == {3: 24.0, 4: 23.0}
    assert decode_frame(PAIR_2).temperatures == {5: 23.0, 6: 23.0}
    assert decode_frame(ICE_HAND).temperatures == {1: 5.0, 2: 30.0}
    empty = decode_frame(EMPTY)
    assert empty.battery == 100 and empty.temperatures == {1: None, 2: None}, empty
    print("1 captured frames decode")

    # 2. Below zero, and things that are not a frame.
    frozen = bytearray(PAIR_0)
    frozen[8:10] = (-1850 & 0xFFFF).to_bytes(2, "big")
    assert decode_frame(bytes(frozen)).temperatures[1] == -18.5
    assert decode_frame(PAIR_0[:19]) is None
    assert decode_frame(bytes.fromhex("ec00010101")) is None
    unknown_pair = bytearray(PAIR_0)
    unknown_pair[6] = 0xFF
    assert decode_frame(bytes(unknown_pair)) is None
    print("2 negative temperatures and non-frames")

    # 3. Listener and entities: readings arrive pair by pair.
    hass = HomeAssistant(tempfile.mkdtemp())
    thermometer = GoveeThermometer(address="AA:BB:CC:DD:EE:FF", sku="H5055")
    listener = ThermometerListener(hass, thermometer)
    heard = []
    remove = listener.async_add_listener(lambda: heard.append(1))
    probes = {
        n: sensor.GoveeProbeTemperature(listener, n) for n in thermometer.probes
    }
    battery = sensor.GoveeThermometerBattery(listener)
    last_seen = sensor.GoveeThermometerLastSeen(listener)
    assert list(probes) == [1, 2, 3, 4, 5, 6]
    assert not any(p.available for p in probes.values())
    assert battery.native_value is None and last_seen.native_value is None

    listener.async_apply(decode_frame(ICE_HAND))
    assert probes[1].native_value == 5.0 and probes[2].native_value == 30.0
    assert probes[1].available and not probes[3].available
    assert battery.native_value == 100 and last_seen.native_value is not None
    listener.async_apply(decode_frame(PAIR_1))
    listener.async_apply(decode_frame(PAIR_2))
    assert [probes[n].native_value for n in probes] == [5.0, 30.0, 24.0, 23.0, 23.0, 23.0]
    assert len(heard) == 3
    print("3 six probes fill in from three frames")

    # 4. A probe pulled out goes unavailable; the others stay.
    pulled = bytearray(ICE_HAND)
    pulled[14:16] = b"\xff\xff"
    listener.async_apply(decode_frame(bytes(pulled)))
    assert probes[1].available and not probes[2].available and probes[3].available
    print("4 unplugged probe is unavailable")

    # 5. Silence: every probe unavailable, battery and last seen keep their value.
    listener._async_went_silent(None)
    assert not any(p.available for p in probes.values())
    assert battery.native_value == 100 and last_seen.native_value is not None
    listener.async_apply(decode_frame(PAIR_0))
    assert probes[1].available and not probes[3].available
    print("5 silence clears the readings, the next frame brings them back")

    # 6. Unique ids and names.
    assert probes[4].unique_id == "AA:BB:CC:DD:EE:FF_probe_4_temperature"
    assert probes[4].translation_placeholders == {"probe": "4"}
    assert battery.unique_id == "AA:BB:CC:DD:EE:FF_battery"
    assert last_seen.unique_id == "AA:BB:CC:DD:EE:FF_last_seen"
    remove()
    listener.stop()
    await hass.async_stop(force=True)
    print("ALL THERMOMETER CHECKS PASS")


asyncio.run(main())
