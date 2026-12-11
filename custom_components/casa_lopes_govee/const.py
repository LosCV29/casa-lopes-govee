"""Constants for the Govee light local integration."""

from datetime import timedelta

DOMAIN = "casa_lopes_govee"
MANUFACTURER = "Govee"

CONF_MULTICAST_ADDRESS_DEFAULT = "239.255.255.250"
CONF_TARGET_PORT_DEFAULT = 4001
CONF_LISTENING_PORT_DEFAULT = 4002
# Seconds between scans. A light whose address is not known yet can only be
# found by multicast, which it misses about 4 times in 10, so scans are frequent.
CONF_DISCOVERY_INTERVAL_DEFAULT = 10

SCAN_INTERVAL = timedelta(seconds=30)
# A device is considered unavailable if we have not heard a status response
# from it for three consecutive poll cycles. This tolerates a single dropped
# UDP response plus some jitter before flapping the entity state.
DEVICE_TIMEOUT = SCAN_INTERVAL * 3
DISCOVERY_TIMEOUT = 5
# Addresses that failed to bind are retried on this cadence rather than every
# poll: the library warns on each address that still fails.
REBIND_INTERVAL = timedelta(minutes=5)

# Passed to GoveeController.cleanup(): how long the library waits for connection_lost
# before force-completing. Our own wait must exceed it, otherwise we walk away while the
# socket is still bound and the next setup fails with EADDRINUSE.
CLEANUP_TIMEOUT = 2
CLEANUP_WAIT_TIMEOUT = 3

# Fields of the LAN scan reply kept per device (the library discards them).
SCAN_KEY_WIFI_FIRMWARE = "wifiVersionSoft"
SCAN_KEY_WIFI_HARDWARE = "wifiVersionHard"
SCAN_KEY_BLE_FIRMWARE = "bleVersionSoft"
SCAN_KEY_BLE_HARDWARE = "bleVersionHard"
SCAN_INFO_KEYS = (
    SCAN_KEY_WIFI_FIRMWARE,
    SCAN_KEY_WIFI_HARDWARE,
    SCAN_KEY_BLE_FIRMWARE,
    SCAN_KEY_BLE_HARDWARE,
)

# Default transition times, in seconds, used when a service call gives none.
TRANSITION_ON = "on"
TRANSITION_OFF = "off"
MAX_TRANSITION_SECONDS = 60

# How a light is currently reached.
CONNECTION_WIFI = "wifi"
CONNECTION_BLUETOOTH = "bluetooth"
CONNECTION_OFFLINE = "offline"
CONNECTIONS = [CONNECTION_WIFI, CONNECTION_BLUETOOTH, CONNECTION_OFFLINE]

# Models confirmed on real hardware to obey plain Bluetooth commands. Tested and
# NOT working (connect, then ignore every frame, including the published
# AES-GCM session handshake): H706A, H7087, H70B6.
BLUETOOTH_CONTROL_MODELS = frozenset({"H61E6"})

# Config entry data key: the last known IP of every light, by fingerprint. Each
# is scanned directly, so finding a light does not depend on multicast.
CONF_DEVICES = "devices"

# Models whose status reports the color and color temperature exactly as they
# were set (confirmed on real hardware), so those commands can be confirmed too.
# Power and brightness are confirmed on every model.
COLOR_READBACK_MODELS = frozenset({"H61E6"})

# Status replies kept per light for the response time sensor (their median).
RESPONSE_SAMPLES = 10
# Seconds a manual status refresh waits for the light to answer.
REFRESH_TIMEOUT = 2.0
# Identify: how many times the light blinks, and seconds between its switches.
IDENTIFY_BLINKS = 2
IDENTIFY_INTERVAL = 0.8

# Seconds after a device is discovered, or commanded over Bluetooth, before
# asking it for its status over the LAN.
STATUS_REQUEST_DELAY = 1.5
