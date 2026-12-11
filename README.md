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
| 0.1.0 | Baseline. Same behavior as the built-in integration: on/off, brightness, color, color temperature, and scenes as light effects. Only the domain and name differ. |
| 0.2.0 | Adds transitions, per-light default transition times, and diagnostic sensors. See below. |
| 0.3.0 | Adds a Bluetooth path for lights that are off Wi-Fi, a connection sensor, and a status request on discovery. |
| 0.3.1 | Limits the Bluetooth path to models confirmed to obey it (H61E6); unanswered Bluetooth commands raise an error. |

## What it adds over the built-in integration

- **Transitions.** `light.turn_on` and `light.turn_off` accept `transition`. The
  LAN API has no fade command, so the integration sends brightness steps, never
  closer than 0.3 s apart. A fade looks stepped, not smooth.
- **Brightness is remembered across a fade-out.** A fade-out ends at 1% before
  switching off. The next plain turn-on goes back to the earlier brightness.
  This memory is lost when Home Assistant restarts.
- **On transition time / Off transition time** (number entities, per light):
  the transition used when a call gives none. Stored by Home Assistant.
- **Wi-Fi firmware, Bluetooth firmware, IP address** (diagnostic sensors, per
  light), read from the light's discovery reply.

## Bluetooth path

Govee lights keep advertising over Bluetooth after they fall off Wi-Fi, and they
accept plain power and brightness commands there (no pairing). Home Assistant's
Bluetooth adapters and proxies are used, so a light only needs to be in range of
one of them. The light's Bluetooth address is the last 6 bytes of its LAN id.

- **Rule:** a light that answered on the LAN within 90 seconds is driven over the
  LAN. Any other light is driven over Bluetooth. There is no retry on the other path.
- **Over Bluetooth:** on, off and brightness. Color, color temperature and scenes
  raise an error, and transitions are skipped.
- **Availability:** a light is available while it is on Wi-Fi or heard over Bluetooth.
- **Connection sensor** (per light): Wi-Fi, Bluetooth or Offline.
- **`casa_lopes_govee.bluetooth_power`** (action, `on: true/false`): switches a
  light over Bluetooth even while it is on Wi-Fi. For testing the Bluetooth path.
- **Works on the H61E6 only.** The H706A, H7087 and H70B6 were tested and do not
  work: they accept the Bluetooth connection and then ignore every plain frame,
  and they do not answer the AES-GCM session handshake other projects use for
  newer models. Those lights go unavailable when they fall off Wi-Fi; their
  connection sensor still shows Bluetooth, meaning powered but off Wi-Fi.
- A Bluetooth command that gets no answer raises an error.
- Tested on real hardware with the H61E6 only. Home Assistant sees a change made
  over Bluetooth at the next LAN status reply.

## Planned

- Power-on behavior and level, if the command the Govee app sends can be captured.
- Segment colors for models that have segments.

## Testing

`tests/check_light_logic.py` runs the light's transition logic against real
Home Assistant classes with a fake device (nothing is sent on the network).
Run it with a Python that has Home Assistant installed:

    python tests/check_light_logic.py custom_components

## Known limits

- **It does not fix Wi-Fi dropouts.** A light that falls off Wi-Fi stays off Wi-Fi;
  the Bluetooth path only keeps power and brightness working meanwhile.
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
