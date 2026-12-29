# SPDX-License-Identifier: AGPL-3.0-only
"""Material sync payload for a slicer. Reads a snapshot and changes nothing.

Every physical slot is reported in order, so a slot's position always matches
the printer. Materials map to presets by exact name with no substitution.
"""

import re

from .drivers import Slot, validate_snapshot

__all__ = ["sync_payload"]

_COLOUR = re.compile(r"#[0-9A-Fa-f]{6}")


def _loaded_slot(slot, number, profiles):
    material = slot.material
    if not isinstance(material, str) or not material or material != material.strip():
        raise ValueError(f"Input {number} has no usable material")
    material = material.upper()
    color = slot.color
    if not isinstance(color, str) or not _COLOUR.fullmatch(color):
        raise ValueError(f"Input {number} has no usable color")
    preset = profiles.get(material)
    if not isinstance(preset, str) or not preset or preset != preset.strip():
        raise ValueError(f"Input {number} has no preset for its material")
    return {
        "number": number,
        "loaded": True,
        "material": material,
        "color": color.upper(),
        "preset": preset,
    }


def sync_payload(layout, snapshot, profiles, *, by_slot=None):
    """Return the version 1 payload for every slot in ``layout``.

    ``profiles`` maps an uppercase material to the exact name of a compatible
    local preset. For grade-specific inventories, ``by_slot`` supplies a
    separate material map for each numbered position. The printer does not need to be idle. Empty or unconfirmed
    slots carry empty strings. Raises ValueError, with no partial result, if
    the inventory or any loaded slot is unusable.
    """
    if not isinstance(profiles, dict):
        raise ValueError("Material profiles must be a mapping")
    try:
        validate_snapshot(layout, snapshot)
        slots = []
        for number, slot in enumerate(snapshot.slots, 1):
            if not isinstance(slot, Slot) or type(slot.loaded) is not bool:
                raise ValueError(f"Input {number} has an unknown state")
            if slot.loaded:
                mapping = profiles if by_slot is None else by_slot.get(number, {})
                slots.append(_loaded_slot(slot, number, mapping))
            else:
                slots.append(
                    {
                        "number": number,
                        "loaded": False,
                        "material": "",
                        "color": "",
                        "preset": "",
                    }
                )
    except (AttributeError, TypeError):
        raise ValueError("Unsupported slot inventory") from None
    return {"version": 1, "slots": slots}
