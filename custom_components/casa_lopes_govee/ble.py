"""Bluetooth control path for Casa Lopes Govee.

Govee lights keep advertising over Bluetooth when they fall off Wi-Fi, and they
accept the same 20-byte commands the Govee app sends. This module sends those
through Home Assistant's Bluetooth stack, so any adapter or proxy in range is
used. This module is the protocol: frames, sealing and the handshake.
session.py holds the open connection.

Older models take the frames as they are. Newer ones ignore plain frames and
want every frame sealed with a session key:

1. We write ``e7 01`` + 17 random bytes, sealed with a fixed key that is the
   same for every light. The light answers ``e7 01`` + a 16-byte session key.
2. We write ``e7 02`` + 17 random bytes, sealed with the fixed key. The light
   answers ``e7 02``. The light does not check what we send in this frame.
3. Every later frame, both ways, is sealed with the session key.

Sealing a frame: AES-128-ECB over bytes 0-15, RC4 over bytes 16-19, same key.
The session key is new on every connection. Worked out from a capture of the
Govee app driving an H7087 and an H70B6, then confirmed against real lights.
"""

import asyncio
import os

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError

from .const import COLOR_LAYOUT_SEGMENTS, COLOR_LAYOUT_WHOLE

WRITE_UUID = "00010203-0405-0607-0809-0a0b0c0d2b11"
NOTIFY_UUID = "00010203-0405-0607-0809-0a0b0c0d2b10"

_COMMAND = 0x33
_QUERY = 0xAA
_HANDSHAKE = 0xE7
_PUSH = 0xEE
_POWER = 0x01
_BRIGHTNESS = 0x04
_COLOR = 0x05
_COLOR_WHOLE = 0x0D
_COLOR_SEGMENTS = 0x15
_SCENE = 0x04
_DIY = 0x0A
# What the Govee app sends after ``33 05 0a`` to play the pattern it uploaded.
_DIY_SLOT = 0x0E
# Effect data that fits a few 20-byte frames goes as ``a3`` frames; data that
# holds a picture goes as two long writes that start ``a4``.
_DATA_FRAMES = 0xA3
_DATA_WRITES = 0xA4
_DATA_TAKEN = 0x58
_PNG = b"\x89PNG"
# Effect data bytes in the first long write, and in both writes together.
LONG_WRITE_DATA = 502
MAX_EFFECT_DATA = 2 * LONG_WRITE_DATA
_FIRMWARE = 0x06

# The key every light uses for the two handshake frames.
_HANDSHAKE_KEY = b"MakingLifeSmarte"

# Seconds to wait for each handshake answer. Real lights answer in about 50 ms.
_HANDSHAKE_WAIT = 3.0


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


def checksum_ok(data: bytes) -> bool:
    """Return True if a 20-byte frame ends in the XOR of its first 19 bytes."""
    if len(data) != 20:
        return False
    checksum = 0
    for value in data[:19]:
        checksum ^= value
    return checksum == data[19]


def power_frame(on: bool) -> bytes:
    """Frame that switches the light on or off."""
    return frame(_COMMAND, _POWER, 0x01 if on else 0x00)


def brightness_frame(brightness_pct: int) -> bytes:
    """Frame that sets brightness, in percent."""
    return frame(_COMMAND, _BRIGHTNESS, max(1, min(100, brightness_pct)))


def color_frame(
    layout: str,
    rgb: tuple[int, int, int],
    kelvin: int = 0,
    segment_mask: int = 0,
) -> bytes:
    """Build a color frame, or a white frame when ``kelvin`` is given.

    For white, ``rgb`` is the color that temperature looks like; the Govee app
    sends both. Two layouts exist, by model:

    whole     33 05 0d R G B                    color
              33 05 0d R G B Kh Kl R G B        white
    segments  33 05 15 01 R G B 00 00 00 00 00 Ml Mh      color
              33 05 15 01 ff ff ff Kh Kl R G B Ml Mh      white

    M is the segment mask, one bit per segment.
    """
    red, green, blue = (max(0, min(255, int(value))) for value in rgb)
    kelvin_bytes = (kelvin >> 8 & 0xFF, kelvin & 0xFF)
    if layout == COLOR_LAYOUT_WHOLE:
        if not kelvin:
            return frame(_COMMAND, _COLOR, _COLOR_WHOLE, red, green, blue)
        return frame(
            _COMMAND, _COLOR, _COLOR_WHOLE,
            red, green, blue, *kelvin_bytes, red, green, blue,
        )  # fmt: skip
    if layout == COLOR_LAYOUT_SEGMENTS:
        mask = (segment_mask & 0xFF, segment_mask >> 8 & 0xFF)
        if not kelvin:
            return frame(
                _COMMAND, _COLOR, _COLOR_SEGMENTS, 0x01,
                red, green, blue, 0, 0, 0, 0, 0, *mask,
            )  # fmt: skip
        return frame(
            _COMMAND, _COLOR, _COLOR_SEGMENTS, 0x01,
            0xFF, 0xFF, 0xFF, *kelvin_bytes, red, green, blue, *mask,
        )  # fmt: skip
    raise ValueError(f"Unknown color layout: {layout}")


def scene_frame(code: int) -> bytes:
    """Frame that plays a scene, by its number in the Govee scene library."""
    return frame(_COMMAND, _COLOR, _SCENE, code & 0xFF, code >> 8)


DIY_FRAME = frame(_COMMAND, _COLOR, _DIY, _DIY_SLOT)


def with_checksum(body: bytes) -> bytes:
    """Return ``body`` followed by the XOR of all its bytes."""
    checksum = 0
    for value in body:
        checksum ^= value
    return body + bytes([checksum])


def effect_data(library_data: bytes) -> bytes:
    """Turn effect data from the Govee scene library into what the app sends.

    The app sends the library's bytes with the first one replaced by ``58``.
    In each picture's settings it also sends ``00 01`` where the library has
    ``00 ff``; those are the two bytes after ``<2 bytes> 64`` that follow the
    end of a picture.
    """
    if not library_data:
        return b""
    data = bytearray(library_data)
    data[0] = _DATA_TAKEN
    end_of_picture = b"IEND\xaeB`\x82"
    at = data.find(end_of_picture)
    while at != -1:
        settings = at + len(end_of_picture)
        if data[settings + 2 : settings + 5] == b"\x64\x00\xff":
            data[settings + 4] = 0x01
        at = data.find(end_of_picture, settings)
    return bytes(data)


def effect_writes(data: bytes) -> list[bytes]:
    """Return the writes that hand effect data to a light, in order.

    Short data goes in 20-byte frames: ``a3 00 01 <frames>`` and 15 bytes, then
    ``a3 <n>`` and 17 bytes each, the last one numbered ``ff``. Data with a
    picture in it goes in two long writes: ``a4 00 00 01 02 00`` and up to 502
    bytes, then ``a4 ff ff`` and the rest. Every write ends in its checksum.
    Taken from captures of the Govee app driving an H6840.
    """
    if not data:
        return []
    if _PNG in data:
        if len(data) > MAX_EFFECT_DATA:
            raise ValueError(f"Effect data of {len(data)} bytes is too long")
        head = bytes([_DATA_WRITES, 0x00, 0x00, 0x01, 0x02, 0x00])
        tail = bytes([_DATA_WRITES, 0xFF, 0xFF])
        return [
            with_checksum(head + data[:LONG_WRITE_DATA]),
            with_checksum(tail + data[LONG_WRITE_DATA:]),
        ]
    if len(data) <= 15:
        raise ValueError(f"Effect data of {len(data)} bytes is too short")
    chunks = [data[:15]] + [data[at : at + 17] for at in range(15, len(data), 17)]
    frames = [frame(_DATA_FRAMES, 0x00, 0x01, len(chunks), *chunks[0])]
    for number, chunk in enumerate(chunks[1:-1], start=1):
        frames.append(frame(_DATA_FRAMES, number, *chunk))
    frames.append(frame(_DATA_FRAMES, 0xFF, *chunks[-1]))
    return frames


def data_taken(reply: bytes) -> bool:
    """Return True for ``a3 58`` or ``a4 58``: the light has the effect data."""
    return (
        len(reply) == 20
        and reply[0] in (_DATA_FRAMES, _DATA_WRITES)
        and reply[1] == _DATA_TAKEN
    )


def acknowledged(reply: bytes) -> int | None:
    """Return the command a light acknowledges with ``33 <command>``, if any."""
    if len(reply) == 20 and reply[0] == _COMMAND:
        return reply[1]
    return None


QUERY_POWER = frame(_QUERY, _POWER)
QUERY_BRIGHTNESS = frame(_QUERY, _BRIGHTNESS)
QUERY_FIRMWARE = frame(_QUERY, _FIRMWARE)


def handshake_frame(step: int) -> bytes:
    """Handshake frame 1 or 2: the step number and 17 random bytes."""
    return frame(_HANDSHAKE, step, *os.urandom(17))


def _aes(key: bytes, block: bytes, encrypt: bool) -> bytes:
    cipher = Cipher(algorithms.AES(key), modes.ECB())  # noqa: S305
    worker = cipher.encryptor() if encrypt else cipher.decryptor()
    return worker.update(block) + worker.finalize()


def _rc4(key: bytes, data: bytes) -> bytes:
    """RC4, which is its own inverse. Only ever run over 4 bytes here."""
    state = list(range(256))
    j = 0
    for i in range(256):
        j = (j + state[i] + key[i % len(key)]) & 0xFF
        state[i], state[j] = state[j], state[i]
    i = j = 0
    out = bytearray()
    for value in data:
        i = (i + 1) & 0xFF
        j = (j + state[i]) & 0xFF
        state[i], state[j] = state[j], state[i]
        out.append(value ^ state[(state[i] + state[j]) & 0xFF])
    return bytes(out)


def _sealed(key: bytes, data: bytes, encrypt: bool) -> bytes:
    """AES over every whole 16-byte block, RC4 over what is left at the end."""
    whole = len(data) // 16 * 16
    blocks = b"".join(
        _aes(key, data[at : at + 16], encrypt) for at in range(0, whole, 16)
    )
    return blocks + _rc4(key, data[whole:])


def seal(key: bytes, data: bytes) -> bytes:
    """Encrypt a frame or a long write for a light that wants them sealed."""
    return _sealed(key, data, True)


def unseal(key: bytes, data: bytes) -> bytes:
    """Decrypt a frame or a long write from a light that seals them."""
    return _sealed(key, data, False)


def session_key(reply: bytes) -> bytes | None:
    """Return the session key from a light's sealed answer to handshake frame 1."""
    if len(reply) != 20:
        return None
    plain = unseal(_HANDSHAKE_KEY, reply)
    if plain[0] != _HANDSHAKE or plain[1] != 0x01 or not checksum_ok(plain):
        return None
    return plain[2:18]


def parse_state(replies: list[bytes]) -> dict[str, bool | int]:
    """Read power and brightness out of the frames a light sends.

    Query replies are ``aa 01 <on>`` and ``aa 04 <percent>``. A light also
    sends ``ee 30 01 <on>`` by itself whenever its power changes.
    """
    state: dict[str, bool | int] = {}
    for reply in replies:
        if len(reply) < 4:
            continue
        if reply[0] == _PUSH and reply[1] == 0x30 and reply[2] == _POWER:
            state["on"] = bool(reply[3])
        if reply[0] != _QUERY:
            continue
        if reply[1] == _POWER:
            state["on"] = bool(reply[2])
        elif reply[1] == _BRIGHTNESS and 0 < reply[2] <= 100:
            state["brightness"] = reply[2]
    return state


def parse_firmware(reply: bytes) -> str | None:
    """Return the firmware version from an ``aa 06`` reply, which is plain text."""
    if len(reply) != 20 or reply[0] != _QUERY or reply[1] != _FIRMWARE:
        return None
    text = reply[2:19].rstrip(b"\x00")
    if not text or not all(0x20 < value < 0x7F for value in text):
        return None
    return text.decode("ascii")


@callback
def async_present(hass: HomeAssistant, fingerprint: str) -> bool:
    """Return True if a connectable adapter or proxy currently hears the light."""
    return bluetooth.async_address_present(
        hass, ble_address(fingerprint), connectable=True
    )


async def async_handshake(client, incoming: asyncio.Queue[bytes], name: str) -> bytes:
    """Run the two handshake frames and return the session key."""

    async def answer(step: int) -> bytes:
        await client.write_gatt_char(
            WRITE_UUID, seal(_HANDSHAKE_KEY, handshake_frame(step)), response=False
        )
        try:
            async with asyncio.timeout(_HANDSHAKE_WAIT):
                while True:
                    reply = await incoming.get()
                    if len(reply) != 20:
                        continue
                    plain = unseal(_HANDSHAKE_KEY, reply)
                    if plain[0] == _HANDSHAKE and plain[1] == step:
                        return reply
        except TimeoutError as err:
            raise HomeAssistantError(
                f"{name} did not answer Bluetooth handshake frame {step}"
            ) from err

    key = session_key(await answer(1))
    if key is None:
        raise HomeAssistantError(
            f"{name} sent a Bluetooth handshake answer that could not be read"
        )
    await answer(2)
    return key
