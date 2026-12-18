"""Constants for Casa Lopes Govee."""

DOMAIN = "casa_lopes_govee"
MANUFACTURER = "Govee"

# Config entry data key: every light, as {light id: model}. The light id is the
# 8-byte id the light has always had here; its last 6 bytes are its Bluetooth
# address.
CONF_LIGHTS = "lights"

# Config entry data key: every meat thermometer, as {Bluetooth address: model}.
# Thermometers are only listened to (see thermometer.py); nothing is connected.
CONF_THERMOMETERS = "thermometers"

# Default transition times, in seconds, used when a service call gives none.
TRANSITION_ON = "on"
TRANSITION_OFF = "off"
MAX_TRANSITION_SECONDS = 60

# How a light is currently reached.
CONNECTION_BLUETOOTH = "bluetooth"
CONNECTION_OFFLINE = "offline"
CONNECTIONS = [CONNECTION_BLUETOOTH, CONNECTION_OFFLINE]

# Models that ignore plain Bluetooth frames and want every frame sealed with a
# session key (see ble.py). H7087, H706A and H70B6 were all driven this way on
# real hardware; the H6840 tree answered the sealed handshake and sealed queries
# (and ignored plain ones) on 2026-12-15.
BLUETOOTH_ENCRYPTED_MODELS = frozenset({"H6840", "H706A", "H7087", "H70B6"})

# Models this integration can drive: H61E6 obeys plain frames (confirmed on real
# hardware), the rest use the sealed session.
BLUETOOTH_CONTROL_MODELS = frozenset({"H61E6"}) | BLUETOOTH_ENCRYPTED_MODELS

# How each model that takes color wants its color frame laid out (see ble.py).
# Taken from captures of the Govee app; a model not listed is brightness only.
COLOR_LAYOUT_WHOLE = "whole"
COLOR_LAYOUT_SEGMENTS = "segments"
BLUETOOTH_COLOR_LAYOUTS = {
    "H6840": COLOR_LAYOUT_WHOLE,
    "H70B6": COLOR_LAYOUT_WHOLE,
    "H7087": COLOR_LAYOUT_SEGMENTS,
}
# Segment mask per model with the segments layout: one bit per segment.
SEGMENT_MASKS = {"H7087": 0x0007}
MIN_KELVIN = 2000
MAX_KELVIN = 9000

# Identify: how many times the light blinks, and seconds between its switches.
IDENTIFY_BLINKS = 2
IDENTIFY_INTERVAL = 0.8

# Entities of the Wi-Fi versions (up to 0.6) that no longer exist. Their
# registry entries are removed at setup. Matched on the end of the unique id.
REMOVED_ENTITY_SUFFIXES = (
    "_scene",
    "_wifi_firmware",
    "_wifi_hardware",
    "_bluetooth_hardware",
    "_ip_address",
    "_response_time",
    "_commands_resent",
)
