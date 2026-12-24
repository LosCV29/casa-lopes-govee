# Casa Lopes Govee

A Home Assistant custom integration that controls Govee lights over Bluetooth
only, with no cloud, no Wi-Fi and no Matter pairing. It works through Home
Assistant's Bluetooth stack, so any adapter or ESPHome Bluetooth proxy in range
of a light is used.

It began as a copy of Home Assistant's built-in `govee_light_local` integration
(Govee LAN API). Version 0.7.0 dropped the LAN side completely.

## Status

| Version | What it does |
| --- | --- |
| 0.1.0 | Baseline. Same behavior as the built-in integration: on/off, brightness, color, color temperature, and scenes as light effects. Only the domain and name differ. |
| 0.2.0 | Adds transitions, per-light default transition times, and diagnostic sensors. See below. |
| 0.3.0 | Adds a Bluetooth path for lights that are off Wi-Fi, a connection sensor, and a status request on discovery. |
| 0.3.1 | Limits the Bluetooth path to models confirmed to obey it (H61E6); unanswered Bluetooth commands raise an error. |
| 0.4.0 | Direct scans of every known light, and confirmation of LAN commands with re-send. |
| 0.4.1 | Scans every 10 seconds instead of 60, so a light with no saved address is found sooner. |
| 0.5.0 | Adds connectivity, last seen, response time, commands re-sent and hardware version sensors, refresh and identify buttons, a scene dropdown and a turn-on brightness number. |
| 0.6.0 | Bluetooth path now works on the H706A, H7087 and H70B6, which want a sealed session. |
| 0.7.0 | Bluetooth only. One held connection per light. The LAN code, UDP port 4002 and the `govee-local-api` library are gone. Lights are brightness only. |
| 0.8.0 | Color and white temperature on the H7087 and H70B6. |
| 0.8.1 | H6840 Christmas tree, over the sealed session, brightness only. |
| 0.9.0 | H5055 six-probe meat thermometer, read from its Bluetooth broadcasts. Listen only: nothing is connected. |
| 0.10.0 | H6840 Christmas tree: color, white temperature, and 109 effects (108 scenes from the Govee app and the "xmas" DIY pattern). |
| 0.11.0 | H5055 cook entities: target temperature, start and end cook, cook time, coldest probe, rate of rise, estimated ready time, a cook problem sensor, and an "in meat" switch per probe. |

## How it works

- **One held connection per light.** A command goes out on a link that is
  already open and, on sealed models, already through its handshake.
- **Heartbeat every 2 seconds** that asks the light for its power and brightness
  in turn, so it is also the state read. A light silent for 10 seconds is
  treated as gone.
- **Reconnects by itself**, waiting 2 seconds at first and up to 30 seconds
  between tries.
- **Every command is read back.** After a power or brightness command the light
  is asked for its state; if it does not report the new value within 2 seconds
  the action raises an error. The steps inside a fade are not read back, only
  the level the fade ends on. Color commands are checked by the light's
  acknowledgement.
- **A light is unavailable while its link is down**, and becomes available once
  it has reported its power state.
- **Each light uses one connection slot** on the adapter or proxy that holds its
  link, for as long as Home Assistant runs. ESPHome proxies have 3 slots unless
  `connection_slots` is raised.

## Supported models

| Model | Frames | Color | Effects |
| --- | --- | --- | --- |
| H61E6 | plain | no | no |
| H6840 | sealed session | yes, whole layout | yes |
| H706A | sealed session | no | no |
| H7087 | sealed session | yes, segments layout | no |
| H70B6 | sealed session | yes, whole layout | no |

## Entities per light

| Entity | What it is |
| --- | --- |
| Light | On, off, brightness, transitions stepped by the integration, and color and white temperature on models with known color frames |
| Connectivity (binary sensor) | On while the Bluetooth link is up |
| Connection (sensor) | `bluetooth` or `offline` |
| Bluetooth firmware (sensor) | Version the light reports |
| Last seen (sensor) | When the light last sent a frame, to the minute |
| Refresh status (button) | Asks the light for its state now |
| Identify (button) | Blinks the light twice and leaves it as it was |
| On / Off transition time (number) | Default fade, used when a call gives none |
| Turn-on brightness (number) | Level the light comes on at; 0 leaves it alone |

## Frames

20 bytes: the command, zero padding, and an XOR checksum in the last byte.
Written without response to `00010203-0405-0607-0809-0a0b0c0d2b11`; the light
answers on `…2b10`. The light's Bluetooth address is the last 6 bytes of its
8-byte id.

- `33 01 00/01` power, `33 04 <1-100>` brightness
- `33 05 0d R G B` color, whole layout; white is `33 05 0d R G B Kh Kl R G B`,
  where R G B is what that temperature looks like
- `33 05 15 01 R G B 00 00 00 00 00 Ml Mh` color, segments layout, M being a
  mask with one bit per segment; white is `33 05 15 01 ff ff ff Kh Kl R G B Ml Mh`
- `33 <command>` sent by the light to acknowledge a command
- `aa 01` power query, `aa 04` brightness query, `aa 06` firmware query
- `ee 30 01 <on>` sent by the light when its power changes

## Sealed session (H6840, H706A, H7087, H70B6)

Worked out from a Bluetooth capture of the Govee app, then confirmed on real
lights. Frames are still the usual 20 bytes on the same two characteristics.

1. Write `e7 01` + 17 random bytes + checksum, sealed with the fixed key
   `MakingLifeSmarte`. The light answers `e7 01` + a 16-byte session key.
2. Write `e7 02` + 17 random bytes + checksum, sealed with the fixed key. The
   light answers `e7 02`. It does not check what this frame carries.
3. Every later frame, both ways, is sealed with the session key.

Sealing: AES-128-ECB over bytes 0 to 15, RC4 over bytes 16 to 19, same key. The
session key is new on every connection. The commands inside are the plain ones
(`33 01 00/01` power, `33 04 <percent>` brightness, `aa 01` / `aa 04` queries).
A write longer than 20 bytes is sealed the same way: AES over every whole
16-byte block, RC4 over what is left at the end.

## Effects (H6840)

Worked out from two Bluetooth captures of the Govee app driving the tree. The
effects of a model are in `scenes/<model>.json`: its scenes from the Govee
app's scene library, and DIY patterns recorded from the app. Nothing is fetched
at run time. They show as the light's effects in Home Assistant.

A scene is its number in the library plus, for most scenes, effect data. The
data is the library's, with the first byte replaced by `58`. Playing one:

1. Hand over the data, if the scene has any.
   - Data without a picture goes in 20-byte frames: `a3 00 01 <frames>` and 15
     bytes, then `a3 <n>` and 17 bytes each, the last one numbered `ff`. The
     light answers `a3 58`.
   - Data with a picture (a PNG, one pixel per light) goes in two long writes
     on the same characteristic: `a4 00 00 01 02 00` and up to 502 bytes, then
     `a4 ff ff` and the rest, each ending in the XOR of its bytes. The light
     answers `a4 58`. The link must carry 509 bytes in one write.
2. Write `33 05 04 <number low> <number high>`. The light answers `33 05`.

A DIY pattern is handed over the same way and played with `33 05 0a 0e`.
"xmas" is the pattern as recorded, so it changes here only when it is recorded
again after a change in the Govee app.

## Meat thermometer (H5055)

The six-probe H5055 broadcasts its readings on its own. This integration only
listens, through the same adapters and proxies, so a thermometer takes no
connection slot. It gives one temperature sensor per probe, a battery sensor
and a last seen sensor. A probe is unavailable while its socket is empty, and
every probe goes unavailable after 90 seconds without a broadcast.

Home Assistant's built-in Govee Bluetooth integration reads the unit this was
written against as nonsense, because that unit broadcasts a different layout
from the one the built-in decoder expects. The layout, and what was and was not
confirmed on real hardware, is described at the top of `thermometer.py`. The
alarm limits set in the Govee app are not decoded.

For a cook it adds entities that live in Home Assistant, not in the thermometer
(see `cook.py`):

- **Target temperature** (number), 175 °F until changed.
- **Probe N in meat** (switches). Off leaves a plugged-in probe out of the rest.
- **Coldest probe**, **Rate of rise** and **Estimated ready**. The probes report
  whole degrees Celsius, so the rate is a line fitted through the last 30
  minutes, unknown for the first 15, and there is no ready time in a stall.
- **Start cook**, **End cook**, **Cook time**, **Cook started**. A running cook
  survives a restart.
- **Cook problem**: on when a running cook loses the thermometer or a probe.

Thermometers are listed in the config entry data under `thermometers`, as
`{"<Bluetooth address>": "H5055"}`. Leave the built-in integration's entry for
the same thermometer disabled or ignored.

## Adding a light

Lights are listed in the config entry data under `lights`, as
`{"<8-byte id>": "<model>"}`. An entry upgraded from 0.6 takes its lights from
the device registry once. There is no discovery flow yet.

## Testing

The checks need a Python that has Home Assistant installed, and send nothing
over the air.

    python tests/check_light_logic.py custom_components
    python tests/check_session.py custom_components
    python tests/check_thermometer.py custom_components
    python tests/check_cook.py custom_components
    python tests/check_effects.py custom_components

`check_light_logic.py` runs the light's fade logic and the other entities
against real Home Assistant classes, and checks frames against a capture of the
Govee app. `check_session.py` runs the held session against a simulated light
that speaks the real protocol: connect, handshake, confirmed commands, a
command the light ignores, a dropped link, a silent light, out of range, stop.
`check_thermometer.py` decodes real broadcasts captured from an H5055 and runs
the probe sensors through plugged, unplugged and silent. `check_effects.py`
builds the writes for four scenes and the DIY pattern from the scenes file and
compares them, sealed and plain, with what the Govee app wrote to an H6840.

## Known limits

- **Effects on the H6840 only**, and no color on the H61E6 and H706A: their
  frames are not known. A call that carries a color still sets power and
  brightness on those.
- **Ten H6840 scenes are left out** (Let It Snow, Winter Twilight, Halloween,
  UFO, Hamburger, Campfire, Carousel, Judy, Nick, Digital Ghosts). Their data
  is over 1004 bytes and no capture shows how the app sends that much.
- Of the 109 effects, six were compared with a capture. Scenes sent in more
  than two 20-byte frames follow the same numbering but were not captured.
- **Effects are not read back.** The effect shown is the last one started from
  Home Assistant; one started in the Govee app does not show.
- **Color is not read back.** A color command is checked by the light's
  acknowledgement, and the color shown is the last one sent from Home
  Assistant. A color set in the Govee app does not show.
- White on the H7087 is built from the color frame's layout, not from a capture.
- **A light needs an adapter or proxy in range with a free connection slot.**
- **No way to add a light from the UI** (see Adding a light).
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
