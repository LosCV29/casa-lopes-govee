"""Offline check of effects against a recording of the Govee app.

tests/fixtures/h6840_capture.json holds what the app wrote to an H6840 tree
for four scenes and one DIY pattern, sealed and plain. The check builds the
same writes from the scenes file and compares them byte for byte. Run with a
Python that has Home Assistant:

    python tests/check_effects.py <folder that contains casa_lopes_govee>
"""

import json
from pathlib import Path
import sys

sys.path.insert(0, sys.argv[1])

from casa_lopes_govee import ble  # noqa: E402
from casa_lopes_govee.const import (  # noqa: E402
    BLUETOOTH_COLOR_LAYOUTS,
    COLOR_LAYOUT_WHOLE,
)
from casa_lopes_govee.effects import load_effects  # noqa: E402

fixture = json.loads(
    (Path(__file__).parent / "fixtures" / "h6840_capture.json").read_text()
)
key = bytes.fromhex(fixture["key"])

# 1. Sealing: long writes come out as the app's did, and open again.
sealed_writes = 0
for name, writes in fixture["long"].items():
    for write in writes:
        plain, sealed = bytes.fromhex(write["plain"]), bytes.fromhex(write["sealed"])
        assert ble.seal(key, plain) == sealed, name
        assert ble.unseal(key, sealed) == plain, name
        sealed_writes += 1
frame = ble.frame(0x33, 0x01, 0x01)
assert ble.unseal(key, ble.seal(key, frame)) == frame and len(ble.seal(key, frame)) == 20
print("1 sealing matches the app on", sealed_writes, "long writes")

# 2. The scenes file gives the app's writes, byte for byte.
effects = load_effects("H6840")
assert next(iter(effects)) == "xmas", "DIY patterns come first"
for name, writes in fixture["long"].items():
    built = [write.hex() for write in ble.effect_writes(effects[name].data)]
    assert built == [write["plain"] for write in writes], name
for name, frames in fixture["short"].items():
    built = [write.hex() for write in ble.effect_writes(effects[name].data)]
    assert built == frames, (name, built)
print("2 writes match the app for", [*fixture["long"], *fixture["short"]])

# 3. Play commands and colors, as recorded from the app.
assert effects["xmas"].code is None
assert effects["Maximalism"].code == 24890 and effects["Meteor"].code == 38
assert ble.scene_frame(24890).hex() == "3305043a61" + "00" * 14 + "69"
assert ble.scene_frame(38).hex() == "3305042600" + "00" * 14 + "14"
assert ble.DIY_FRAME.hex() == "33050a0e" + "00" * 15 + "32"
assert BLUETOOTH_COLOR_LAYOUTS["H6840"] == COLOR_LAYOUT_WHOLE
assert ble.color_frame(COLOR_LAYOUT_WHOLE, (255, 0, 0)).hex() == (
    "33050dff0000" + "00" * 13 + "c4"
)
assert ble.color_frame(COLOR_LAYOUT_WHOLE, (0xFF, 0xBD, 0x6F), 3100).hex() == (
    "33050dffbd6f0c1cffbd6f" + "00" * 8 + "2b"
)
print("3 play commands and colors match the app")

# 4. Every effect in the file builds into writes the light can take.
kinds = {"number only": 0, "frames": 0, "long writes": 0}
for effect in effects.values():
    writes = ble.effect_writes(effect.data)
    if not writes:
        assert effect.code is not None, effect.name
        kinds["number only"] += 1
    elif len(writes[0]) == 20:
        assert all(len(w) == 20 and ble.checksum_ok(w) for w in writes), effect.name
        assert writes[0][:4] == bytes([0xA3, 0x00, 0x01, len(writes)]), effect.name
        assert [w[1] for w in writes[1:]] == [*range(1, len(writes) - 1), 0xFF]
        kinds["frames"] += 1
    else:
        assert len(writes) == 2 and len(writes[0]) <= 509, effect.name
        assert writes[0][:7].hex() == "a4000001020058", effect.name
        assert writes[1][:3].hex() == "a4ffff", effect.name
        kinds["long writes"] += 1
    assert effect.data == b"" or effect.data[0] == 0x58, effect.name
assert sum(kinds.values()) == len(effects) == 109, kinds
print("4 all", len(effects), "effects build:", kinds)

# 5. Data that does not fit two long writes is refused, not cut short.
try:
    ble.effect_writes(b"\x58\x89PNG" + bytes(1001))
except ValueError as err:
    print("5 refused:", err)
else:
    raise AssertionError("oversized effect data must be refused")
assert load_effects("H0000") == {}

print("ALL EFFECT CHECKS PASS")
