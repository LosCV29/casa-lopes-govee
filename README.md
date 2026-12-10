# Casa Lopes Govee

A Home Assistant custom integration that controls Govee lights over the local
network (Govee LAN API, UDP), with no cloud and no Matter pairing.

It starts as a copy of Home Assistant's built-in `govee_light_local` integration
(release 2026.12.1) under its own domain, `casa_lopes_govee`. The goal is to add
the entities the built-in integration does not have, so every Govee light in the
house can run on one local integration.

## Status

| Version | What it does |
| --- | --- |
| 0.1.0 | Baseline. Same behavior as the built-in integration: on/off, brightness, color, color temperature, and scenes as light effects. Only the domain and name differ. Not yet installed or tested as a custom integration. |

## Planned

- Music mode select, sent through the LAN passthrough command (`ptReal`).
- More scenes and segment colors, per model.
- On and off transitions, done in software by stepping brightness. The LAN API
  has no fade command.
- Power-on behavior and level, if the command the Govee app sends can be captured.
- Firmware version sensor, read from the discovery reply.

## Known limits

- **It does not fix Wi-Fi dropouts.** A light that falls off Wi-Fi is unreachable
  over LAN as well.
- **It cannot run next to the built-in integration.** Both listen on UDP port
  4002. Remove the built-in "Govee lights local" entry before adding this one.
- **Scene and music mode are not reported back.** The light's status reply only
  carries on/off, brightness, color and color temperature, so those entities show
  the last value Home Assistant sent.
- **LAN Control must be on** for each light in the Govee app (device settings).
  Some firmware turns it back off by itself.
- No firmware "update available" entity. That information is cloud only.

## Install

HACS: add this repository as a custom repository of type "Integration",
download it, restart Home Assistant, then add "Casa Lopes Govee" under
Settings, Devices & services.

Manual: copy `custom_components/casa_lopes_govee` into the `custom_components`
folder of the Home Assistant config directory and restart.

## Credits and license

Derived from Home Assistant Core's `govee_light_local` integration by
@Galorhallen. Apache License 2.0. See `LICENSE` and `NOTICE`.
