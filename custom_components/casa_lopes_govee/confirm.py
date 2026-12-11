"""Confirm that a light did what it was told, and send again when it did not.

A LAN command is one UDP datagram with no acknowledgement, so a lost datagram
leaves the light unchanged while the caller believes it worked. After a command
the confirmer asks the light for its status and compares it with what was
asked for. Anything the light does not report is sent again.

Measured on real lights: status reflects a command about 0.5 s after it is
sent, and status requests closer together than that crowd out commands.
"""

import asyncio
from collections.abc import Awaitable, Callable
import logging
from typing import Any

_LOGGER = logging.getLogger(__name__)

# Seconds between a command and the status request that checks it.
CONFIRM_DELAY = 0.5
# Seconds to wait for the reply to one status request.
CONFIRM_TIMEOUT = 0.5
# Status checks after each send before sending again.
CONFIRM_LOOKS = 2
# Times a command is sent in total before giving up.
CONFIRM_SENDS = 3

# Keys of the state a light reports and a command can ask for.
FIELD_ON = "on"
FIELD_BRIGHTNESS = "brightness"
FIELD_RGB = "rgb"
FIELD_KELVIN = "kelvin"

type State = dict[str, Any]


def unconfirmed(expected: State, reported: State | None) -> State:
    """Return the expected fields the reported state does not match."""

    if reported is None:
        return dict(expected)
    return {
        field: value
        for field, value in expected.items()
        if reported.get(field) != value
    }


class CommandConfirmer:
    """Track what each light was asked to do until the light reports it."""

    def __init__(
        self,
        read_status: Callable[[Any, float], Awaitable[State | None]],
        resend: Callable[[Any, State], Awaitable[None]],
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        """Initialize with the functions that read a light and command it."""
        self._read_status = read_status
        self._resend = resend
        self._sleep = sleep
        self._expected: dict[str, State] = {}
        # Times a command had to be sent again, per light, since start.
        self.resends: dict[str, int] = {}

    def expect(self, key: str, **fields: Any) -> None:
        """Record what a command just asked a light for."""

        expected = self._expected.setdefault(key, {})
        expected.update(fields)
        # A light is in one color mode at a time; the newer command wins.
        if FIELD_RGB in fields:
            expected.pop(FIELD_KELVIN, None)
        elif FIELD_KELVIN in fields:
            expected.pop(FIELD_RGB, None)

    def forget(self, key: str, *fields: str) -> None:
        """Stop checking fields that a command sent without confirmation changed."""

        expected = self._expected.get(key)
        if expected is None:
            return
        for field in fields:
            expected.pop(field, None)

    def pending(self, key: str) -> bool:
        """Return True if a light still has something to confirm."""

        return bool(self._expected.get(key))

    async def async_run(self, key: str, device: Any, name: str) -> bool:
        """Check a light until it reports what was asked; return False if it never does.

        The expectations are read again on every check, so a newer command
        replaces an older one instead of being fought over.
        """

        try:
            missing: State = {}
            for send in range(1, CONFIRM_SENDS + 1):
                for _look in range(CONFIRM_LOOKS):
                    await self._sleep(CONFIRM_DELAY)
                    reported = await self._read_status(device, CONFIRM_TIMEOUT)
                    missing = unconfirmed(self._expected.get(key, {}), reported)
                    if not missing:
                        return True
                if send < CONFIRM_SENDS:
                    _LOGGER.warning(
                        "%s did not confirm %s; sending it again (send %d of %d)",
                        name,
                        missing,
                        send + 1,
                        CONFIRM_SENDS,
                    )
                    self.resends[key] = self.resends.get(key, 0) + 1
                    await self._resend(device, missing)
            _LOGGER.error(
                "%s never confirmed %s after %d sends; the light did not do it",
                name,
                missing,
                CONFIRM_SENDS,
            )
            return False
        finally:
            self._expected.pop(key, None)
