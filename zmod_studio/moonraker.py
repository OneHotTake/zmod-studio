"""Z-Mod over Moonraker. No command, queue or print-start endpoints."""

import hashlib
import math
import os
import re
from urllib.parse import quote, urlsplit

import httpx

from .drivers import Slot, Snapshot, validate_snapshot


def read_slots(layout, status):
    z = status.get("zmod_color")
    if layout.kind == "single":
        if z and (z.get("ifs") or int(z.get("color_limit", 0)) > 1):
            raise ValueError("Detected a multi-input system on a single-input profile")
        return (Slot(1, False),)
    if (
        not z
        or int(z["color_limit"]) != layout.count
        or len(z["slots"]) != layout.count
    ):
        raise ValueError("Missing or mismatched Z-Mod inventory")
    if layout.kind == "ifs" and not z.get("ifs"):
        raise ValueError("IFS not confirmed by Z-Mod")
    slots = []
    for item in z["slots"]:
        i = int(item["ID"])
        lane = status.get(f"AFC_stepper lane{i}") or status.get(f"AFC_lane lane{i}")
        loaded = item.get("hasFilament") is True
        if lane is not None:
            loaded = loaded and lane.get("prep") is True and lane.get("load") is True
        material = (
            str((lane or {}).get("material") or item.get("Material") or "")
            .strip()
            .upper()
        )
        color = (
            str((lane or {}).get("color") or item.get("HEX") or "")
            .strip()
            .upper()
            .lstrip("#")
        )
        if not loaded or material in ("", "?"):
            slots.append(Slot(i, False))
        else:
            slots.append(
                Slot(
                    i,
                    True,
                    material,
                    "#" + color if re.fullmatch("[A-F0-9]{6}", color) else "",
                )
            )
    return tuple(sorted(slots, key=lambda slot: slot.number))


class Moonraker:
    def __init__(self, config, layout, transport=None):
        url = urlsplit(config["url"])
        if (
            url.scheme not in ("http", "https")
            or not url.hostname
            or url.username is not None
            or url.path not in ("", "/")
            or url.query
            or url.fragment
        ):
            raise ValueError("Use a Moonraker origin without credentials or path")
        headers = {}
        if config.get("key_env"):
            key = os.environ.get(config["key_env"])
            if not key:
                raise ValueError("Moonraker key environment variable is unset")
            headers["X-Api-Key"] = key
        self.layout = layout
        self.storage_during_print = config.get("allow_storage_during_print") is True
        self.client = httpx.Client(
            base_url=config["url"],
            headers=headers,
            transport=transport,
            trust_env=False,
            follow_redirects=False,
            timeout=5,
        )

    def _request(self, method, path, **kwargs):
        try:
            response = self.client.request(method, path, **kwargs)
            response.raise_for_status()
            body = response.json()
            if not isinstance(body, dict) or "error" in body:
                raise ValueError
            result = body.get("result", body)
            if not isinstance(result, dict) or "error" in result:
                raise ValueError
            return result
        except (httpx.HTTPError, ValueError) as exc:
            raise ValueError("Moonraker unavailable or invalid response") from exc

    def snapshot(self):
        try:
            names = set(self._request("GET", "/printer/objects/list")["objects"])
            if "gcode_macro ZFLASH" not in names or not names.intersection(
                {"gcode_macro _ZSDCARD_PRINT_FILE", "gcode_macro _PRINT_FILE"}
            ):
                raise ValueError("Z-Mod macros not detected")
            wanted = {
                "print_stats",
                "webhooks",
                "virtual_sdcard",
                "zmod_color",
                "heater_bed",
                "heater_generic chamber_heater",
            }
            wanted.update(
                n
                for n in names
                if re.fullmatch(r"extruder[0-9]*|AFC_(?:stepper|lane) lane[0-9]+", n)
            )
            query = "&".join(quote(n, safe="") for n in sorted(names & wanted))
            status = self._request("GET", "/printer/objects/query?" + query)["status"]
            if not (names & wanted).issubset(status):
                raise ValueError("Incomplete Moonraker snapshot")
            sd = status.get("virtual_sdcard", {})
            ready = (
                status["webhooks"]["state"] == "ready" and sd.get("is_active") is False
            )
            storage_only = False
            if (
                self.storage_during_print
                and status["print_stats"]["state"] == "printing"
                and sd.get("is_active") is True
                and status["webhooks"]["state"] == "ready"
            ):
                queue = self._request("GET", "/server/job_queue/status")
                storage_only = (
                    queue.get("queue_state") == "paused"
                    and queue.get("queued_jobs") == []
                )
                ready = storage_only
            temps = tuple(
                (k, round(v["temperature"], 1))
                for k, v in sorted(status.items())
                if k.startswith(("heater", "extruder"))
                and math.isfinite(v.get("temperature", 0))
                and "temperature" in v
            )
            snap = Snapshot(
                ready,
                status["print_stats"]["state"],
                read_slots(self.layout, status),
                float(sd.get("progress") or 0),
                temps,
                storage_only,
            )
            return validate_snapshot(self.layout, snap)
        except (KeyError, TypeError, AttributeError, OverflowError, ValueError) as exc:
            raise ValueError("Unsupported Z-Mod status schema") from exc

    def upload(self, name, data):
        if not re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]{0,94}\.gcode", name):
            raise ValueError("Invalid upload basename")
        listing = self._request("GET", "/server/files/directory?path=gcodes")
        if (
            not isinstance(listing.get("files"), list)
            or any(
                not isinstance(item, dict) or item.get("filename") == name
                for item in listing["files"]
            )
            or listing.get("disk_usage", {}).get("free", 0) < len(data) * 2 + 10485760
        ):
            raise ValueError("Cannot confirm space and a unique destination")
        result = self._request(
            "POST",
            "/server/files/upload",
            timeout=90,
            data={
                "root": "gcodes",
                "print": "false",
                "checksum": hashlib.sha256(data).hexdigest(),
            },
            files={"file": (name, data, "application/octet-stream")},
        )
        item = result.get("item") or {}
        if (
            not isinstance(item, dict)
            or item.get("path") != name
            or item.get("root") != "gcodes"
            or item.get("size") != len(data)
            or result.get("print_started") is not False
            or result.get("print_queued") is not False
        ):
            raise ValueError(
                "Transfer unconfirmed. Inspect the printer before retrying."
            )
