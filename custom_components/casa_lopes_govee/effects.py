"""Effects a light can play: Govee's scenes and patterns saved from the app.

Each model with effects has a file in ``scenes/``, named after the model. It
holds the model's scenes from the Govee app's scene library and the DIY
patterns recorded from the app. Nothing is fetched at run time.

A scene is played by handing the light its effect data, if it has any, and
then its scene number. A DIY pattern is played by handing over its data and
then the DIY command. See ble.py for the writes.
"""

import base64
from dataclasses import dataclass
import json
from pathlib import Path

from . import ble

_SCENES = Path(__file__).parent / "scenes"


@dataclass(frozen=True)
class Effect:
    """One effect, with its data as the Govee app sends it."""

    name: str
    data: bytes
    # Scene number in the Govee library; None for a DIY pattern.
    code: int | None


def load_effects(sku: str) -> dict[str, Effect]:
    """Read a model's effects by name: DIY patterns first, then the scenes.

    Returns an empty dict for a model with no file. Reads a file, so call it
    off the event loop.
    """
    path = _SCENES / f"{sku}.json"
    if not path.is_file():
        return {}
    library = json.loads(path.read_text(encoding="utf-8"))
    effects: dict[str, Effect] = {}
    for pattern in library.get("diy", []):
        # Recorded from the app, so already in the form the app sends.
        effects[pattern["name"]] = Effect(
            pattern["name"], base64.b64decode(pattern["data"]), None
        )
    for scene in library.get("scenes", []):
        data = ble.effect_data(base64.b64decode(scene["data"]))
        if len(data) > ble.MAX_EFFECT_DATA or scene["name"] in effects:
            continue
        effects[scene["name"]] = Effect(scene["name"], data, int(scene["code"]))
    return effects
