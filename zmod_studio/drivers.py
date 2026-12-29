"""Driver API v1. Slots are one-based. Logical T numbers are zero-based."""

import re
from dataclasses import dataclass
from importlib.metadata import entry_points
from typing import Protocol


@dataclass(frozen=True)
class Slot:
    number: int
    loaded: bool
    material: str = ""
    color: str = ""


@dataclass(frozen=True)
class Snapshot:
    ready: bool
    state: str
    slots: tuple[Slot, ...]
    progress: float = 0
    temperatures: tuple[tuple[str, float], ...] = ()
    storage_only: bool = False


@dataclass(frozen=True)
class Layout:
    kind: str
    count: int

    def __post_init__(self):
        if (
            self.kind not in {"single", "ifs", "heads"}
            or type(self.count) is not int
            or not 1 <= self.count <= 16
        ):
            raise ValueError("Unsupported material layout")
        if self.kind == "single" and self.count != 1:
            raise ValueError("A single spool has one input")


class Driver(Protocol):
    def snapshot(self) -> Snapshot: ...
    def upload(self, name: str, data: bytes) -> None: ...


def layout_for(model: str, inputs: int | None = None) -> Layout:
    if model in ("ad5m", "ad5m-pro") and inputs in (None, 1):
        return Layout("single", 1)
    if model in ("c5", "c5-pro") and inputs in (None, 4):
        return Layout("heads", 4)
    if model == "ad5x" and inputs in (1, 4, 8, 12, 16):
        return Layout("single" if inputs == 1 else "ifs", inputs)
    raise ValueError(
        "Select ad5m, ad5m-pro, c5, c5-pro or ad5x with 1/4/8/12/16 inputs"
    )


def open_driver(config: dict) -> tuple[Layout, Driver]:
    name = config.get("driver", "zmod")
    if name in ("zmod", "demo"):
        layout = layout_for(config["model"], config.get("inputs"))
        if name == "demo":
            return layout, Demo(layout)
        from .moonraker import Moonraker

        return layout, Moonraker(config, layout)
    matches = list(entry_points(group="zmod_studio.drivers.v1", name=name))
    if len(matches) != 1:
        raise ValueError("Install exactly one matching driver")
    return matches[0].load()(config)


class Demo:
    def __init__(self, layout):
        self.layout = layout

    def snapshot(self):
        palette = ("#C33D42", "#268B80", "#416CAF", "#E9AD38")
        slots = tuple(
            Slot(i + 1, True, "PLA", palette[i % 4]) for i in range(self.layout.count)
        )
        return Snapshot(True, "demo", slots, temperatures=(("Bed", 22.0),))

    def upload(self, name, data):
        raise ValueError("Demo cannot transfer files")


def validate_snapshot(layout, status):
    if not isinstance(status, Snapshot) or [s.number for s in status.slots] != list(
        range(1, layout.count + 1)
    ):
        raise ValueError("Slot inventory does not match configured layout")
    return status


def problems(job, layout, status):
    """Direct correspondence only. Never silently remap a sliced heater or tool."""
    validate_snapshot(layout, status)
    errors = []
    if not status.ready or (
        not (status.state == "printing" and status.storage_only)
        and status.state
        not in {
            "standby",
            "complete",
            "cancelled",
            "demo",
        }
    ):
        errors.append("Printer is not idle and ready")
    if layout.kind == "single":
        return errors
    for i in job["tools"]:
        if not 0 <= i < layout.count:
            raise ValueError("Input outside layout")
        slot = status.slots[i]
        if slot.loaded is not True:
            errors.append(f"Input {i + 1} is empty or unconfirmed")
        elif not slot.material or slot.material.upper() != job["materials"][i].upper():
            errors.append(f"Input {i + 1} material differs from the slice")
        elif not re.fullmatch("#[0-9A-Fa-f]{6}", slot.color) or job["colors"][
            i
        ].upper() not in (slot.color.upper(), slot.color.upper() + "FF"):
            errors.append(f"Input {i + 1} color differs from the slice")
    return errors
