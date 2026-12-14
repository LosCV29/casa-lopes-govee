"""Shared device description for Casa Lopes Govee entities."""

from homeassistant.helpers.device_registry import DeviceInfo

from .const import DOMAIN, MANUFACTURER
from .session import GoveeLight


def govee_device_info(device: GoveeLight) -> DeviceInfo:
    """Return the device registry entry shared by all entities of a light."""
    return DeviceInfo(
        identifiers={(DOMAIN, device.fingerprint)},
        name=device.sku,
        manufacturer=MANUFACTURER,
        model_id=device.sku,
        serial_number=device.fingerprint,
    )
