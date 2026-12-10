"""Shared device description for Casa Lopes Govee entities."""

from govee_local_api import GoveeDevice

from homeassistant.helpers.device_registry import DeviceInfo

from .const import (
    DOMAIN,
    MANUFACTURER,
    SCAN_KEY_WIFI_FIRMWARE,
    SCAN_KEY_WIFI_HARDWARE,
)
from .coordinator import GoveeLocalApiCoordinator


def govee_device_info(
    coordinator: GoveeLocalApiCoordinator, device: GoveeDevice
) -> DeviceInfo:
    """Return the device registry entry shared by all entities of a light."""
    scan_info = coordinator.scan_info(device)
    return DeviceInfo(
        identifiers={
            # Serial numbers are unique identifiers within a specific domain
            (DOMAIN, device.fingerprint)
        },
        name=device.sku,
        manufacturer=MANUFACTURER,
        model_id=device.sku,
        serial_number=device.fingerprint,
        sw_version=scan_info.get(SCAN_KEY_WIFI_FIRMWARE),
        hw_version=scan_info.get(SCAN_KEY_WIFI_HARDWARE),
    )
