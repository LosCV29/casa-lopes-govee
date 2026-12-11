"""Bluetooth control path for Casa Lopes Govee.

Govee lights keep advertising over Bluetooth when they fall off Wi-Fi, and they
accept the same plain 20-byte commands the Govee app sends. This module sends
those through Home Assistant's Bluetooth stack, so any adapter or proxy in range
is used. Only power and brightness are implemented.
"""

import asyncio
import contextlib

from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError

WRITE_UUID = "00010203-0405-0607-0809-0a0b0c0d2b11"
NOTIFY_UUID = "00010203-0405-0607-0809-0a0b0c0d2b10"

_COMMAND = 0x33
_QUERY = 0xAA
_POWER = 0x01
_BRIGHTNESS = 0x04

# Pause between writes; the light drops commands sent back to back.
_WRITE_GAP = 0.3
_REPLY_WAIT = 0.6


def ble_address(fingerprint: str) -> str:
    """Return the Bluetooth address of a light: the last 6 bytes of its LAN id."""
    return fingerprint[-17:].upper()


def frame(*data: int) -> bytes:
    """Build a 20-byte Govee frame: payload, zero padding, XOR checksum."""
    body = bytearray(data) + bytearray(19 - len(data))
    checksum = 0
    for value in body:
        checksum ^= value
    return bytes(body + bytes([checksum]))


def power_frame(on: bool) -> bytes:
    """Frame that switches the light on or off."""
    return frame(_COMMAND, _POWER, 0x01 if on else 0x00)


def brightness_frame(brightness_pct: int) -> bytes:
    """Frame that sets brightness, in percent."""
    return frame(_COMMAND, _BRIGHTNESS, max(1, min(100, brightness_pct)))


def parse_state(replies: list[bytes]) -> dict[str, bool | int]:
    """Read power and brightness out of the light's query replies."""
    state: dict[str, bool | int] = {}
    for reply in replies:
        if len(reply) < 3 or reply[0] != _QUERY:
            continue
        if reply[1] == _POWER:
            state["on"] = bool(reply[2])
        elif reply[1] == _BRIGHTNESS and 0 < reply[2] <= 100:
            state["brightness"] = reply[2]
    return state


@callback
def async_present(hass: HomeAssistant, fingerprint: str) -> bool:
    """Return True if a connectable adapter or proxy currently hears the light."""
    return bluetooth.async_address_present(
        hass, ble_address(fingerprint), connectable=True
    )


async def async_send(
    hass: HomeAssistant, fingerprint: str, name: str, frames: list[bytes]
) -> dict[str, bool | int]:
    """Send frames to a light over Bluetooth and return the state it reports."""
    address = ble_address(fingerprint)
    ble_device = bluetooth.async_ble_device_from_address(
        hass, address, connectable=True
    )
    if ble_device is None:
        raise HomeAssistantError(
            f"{name} ({address}) is not in Bluetooth range of any adapter or proxy"
        )

    replies: list[bytes] = []
    try:
        client = await establish_connection(
            BleakClientWithServiceCache, ble_device, name, max_attempts=3
        )
    except (BleakError, TimeoutError) as err:
        raise HomeAssistantError(
            f"Could not connect to {name} over Bluetooth: {err}"
        ) from err

    try:
        await client.start_notify(
            NOTIFY_UUID, lambda _sender, data: replies.append(bytes(data))
        )
        for data in [*frames, frame(_QUERY, _POWER), frame(_QUERY, _BRIGHTNESS)]:
            await client.write_gatt_char(WRITE_UUID, data, response=False)
            await asyncio.sleep(_WRITE_GAP)
        await asyncio.sleep(_REPLY_WAIT)
    except (BleakError, TimeoutError) as err:
        raise HomeAssistantError(
            f"Bluetooth command to {name} failed: {err}"
        ) from err
    finally:
        with contextlib.suppress(BleakError, TimeoutError):
            await client.disconnect()

    state = parse_state(replies)
    if not state:
        # Newer models accept the connection and then ignore every plain frame.
        raise HomeAssistantError(
            f"{name} did not answer over Bluetooth; this model does not accept "
            "plain Bluetooth commands"
        )
    return state
