# SPDX-License-Identifier: AGPL-3.0-only
"""Creality K2 Plus. Native inventory, local review and optional file storage."""

import argparse
import hashlib
import ipaddress
import json
import math
import re
import secrets
import threading
import time
import tomllib
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import websocket
from python_multipart import parse_form
from zmod_studio.__main__ import local_key
from zmod_studio.drivers import Layout, Slot, Snapshot
from zmod_studio.moonraker import Moonraker
from zmod_studio.preflight import inspect_gcode
from zmod_studio.sync import sync_payload

BASE = Path(__file__).resolve().parent
LIMIT = 128 * 1024**2


def lan(address):
    ip = ipaddress.IPv4Address(address)
    if not any(
        ip in ipaddress.IPv4Network(net)
        for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
    ):
        raise ValueError("Set the K2 Plus LAN address in your private configuration")
    return str(ip)


@dataclass(frozen=True)
class Config:
    address: str
    port: int
    preset: str
    boxes: int
    profiles: dict[str, dict[str, str]]
    allow_upload: bool = False
    key_env: str = ""

    @classmethod
    def read(cls, path):
        with path.open("rb") as f:
            cfg = cls(**tomllib.load(f))
        if type(cfg.boxes) is not int or cfg.boxes not in (1, 2):
            raise ValueError("Expected one or two CFS units")
        if type(cfg.port) is not int or not 1024 <= cfg.port <= 65535:
            raise ValueError("Invalid port")
        if type(cfg.allow_upload) is not bool or not cfg.preset.strip():
            raise ValueError("Invalid settings")
        names = set()
        for material, grades in cfg.profiles.items():
            if (
                not material
                or material != material.strip().upper()
                or not isinstance(grades, dict)
            ):
                raise ValueError("Expected upper-case material with grade mappings")
            for grade, preset in grades.items():
                if not grade.strip() or not preset.strip() or preset in names:
                    raise ValueError("Each grade needs its own named preset")
                names.add(preset)
        if not names:
            raise ValueError("Missing filament profiles")
        return cfg

    @property
    def layout(self):
        return Layout("ifs", self.boxes * 4)


def inventory(cfg, status, boxes):
    if status.get("model") != "F008" or status.get("cfsConnect") != 1:
        raise ValueError("Expected K2 Plus with connected CFS")
    slots = {}
    names = {}
    seen = set()
    for box in boxes:
        if box.get("type") == 1 and box.get("id") == 0:
            continue  # external holder
        number = box["id"]
        if (
            type(number) is not int
            or number not in range(1, cfg.boxes + 1)
            or number in seen
            or box["type"] != 0
            or box["state"] != 1
        ):
            raise ValueError("Unexpected CFS inventory")
        seen.add(number)
        for bay in box["materials"]:
            idx = bay["id"]
            if type(idx) is not int or idx not in range(4):
                raise ValueError("Invalid bay")
            pos = 4 * (number - 1) + idx + 1
            if (
                pos in slots
                or type(bay["state"]) is not int
                or bay["state"] not in (0, 1)
            ):
                raise ValueError("Uncertain bay state")
            if bay["state"] == 0:
                slots[pos] = Slot(pos, False)
                continue
            color = re.sub(r"^#0(?=[a-fA-F0-9]{6}$)", "#", bay["color"]).upper()
            material = bay["type"].upper()
            if not re.fullmatch("#[A-F0-9]{6}", color) or not material:
                raise ValueError("Missing spool details")
            slots[pos] = Slot(pos, True, material, color)
            names[pos] = bay["name"]
    if len(slots) != cfg.layout.count:
        raise ValueError("Incomplete inventory")
    return [
        dict(
            number=i,
            bay=f"{1 + (i - 1) // 4}{'ABCD'[(i - 1) % 4]}",
            material=s.material,
            color=s.color,
            loaded=s.loaded,
            name=names.get(i, ""),
            preset=cfg.profiles.get(s.material, {}).get(names.get(i), ""),
        )
        for i, s in sorted(slots.items())
    ]


def sync(cfg, slots):
    # Resolve each bay separately. Different grades of PLA can coexist.
    positions = tuple(
        Slot(s["number"], s["loaded"], s["material"], s["color"]) for s in slots
    )
    grades = {s["number"]: {s["material"]: s["preset"]} for s in slots}
    snapshot = Snapshot(False, "inventory", positions)
    return dict(
        machine=cfg.preset, **sync_payload(cfg.layout, snapshot, {}, by_slot=grades)
    )


def read_printer(cfg):
    ip = lan(cfg.address)
    ws = websocket.create_connection(
        f"ws://{ip}:9999/", timeout=3, redirect_limit=0, http_no_proxy=[str(ip)]
    )
    try:
        status = json.loads(ws.recv())
        if status.get("model") != "F008":
            raise ValueError("Wrong printer")
        ws.send('{"method":"get","params":{"boxsInfo":1}}')
        deadline = time.monotonic() + 3
        for _ in range(24):
            if time.monotonic() >= deadline:
                break
            packet = json.loads(ws.recv())
            if "boxsInfo" in packet:
                slots = inventory(cfg, status, packet["boxsInfo"]["materialBoxs"])
                temps = [
                    round(float(status[k]), 1)
                    for k in ("nozzleTemp", "bedTemp0", "boxTemp")
                ]
                if not all(map(math.isfinite, temps)):
                    raise ValueError("No temperatures")
                return dict(slots=slots, temps=temps)
        raise ValueError("No inventory")
    finally:
        ws.close(timeout=1)


@dataclass
class Review:
    created: float
    uid: str
    material: str
    color: str
    preset: str
    digest: str
    position: int | None

    data: bytes = field(default=b"", repr=False)
    transfer: str = ""

    def display(self, slots):
        matches = [
            s["bay"]
            for s in slots
            if (self.position is None or s["number"] == self.position)
            and s["loaded"]
            and s["material"] == self.material
            and s["color"] == self.color
            and s["preset"] == self.preset
        ]
        return dict(
            uid=self.uid,
            material=self.material,
            color=self.color,
            preset=self.preset,
            digest=self.digest,
            matches=matches,
            transfer=self.transfer,
        )


def inspect(cfg, data):
    job = inspect_gcode(data, preset=cfg.preset, tools=cfg.layout.count, heaters=1)
    if len(job["tools"]) != 1 or len(job["materials"]) > cfg.layout.count:
        raise ValueError("Use a single material per plate for this review.")
    tool = job["tools"][0]
    material = job["materials"][tool]
    ids = re.findall(rb"^; filament_settings_id = (.+)$", data, re.M)
    if len(ids) != 1 or len(ids[0].split(b";")) != len(job["materials"]):
        raise ValueError("Expected one preset per project filament")
    name = ids[0].split(b";")[tool].strip().strip(b'"').decode()
    if name not in cfg.profiles.get(material, {}).values():
        raise ValueError("Check the K2 Plus filament preset")
    color = job["colors"][tool].upper()
    if len(color) == 9 and color.endswith("FF"):
        color = color[:7]
    return Review(
        time.time(),
        secrets.token_hex(12),
        material,
        color,
        name,
        hashlib.sha256(data).hexdigest(),
        tool + 1 if len(job["materials"]) > 1 else None,
        data if cfg.allow_upload else b"",
    )


def multipart(headers, stream, patched):
    fields, files = [], []

    def file(item):
        files.append(item)
        if (
            len(files) > 1
            or item.field_name != b"file"
            or not item.file_name
            or not item.file_name.lower().endswith(b".gcode")
        ):
            raise ValueError("Expected one G-code file")

    try:
        parse_form(
            {
                "Content-Type": headers["Content-Type"].encode(),
                "Content-Length": headers["Content-Length"].encode(),
            },
            stream,
            lambda x: fields.append((x.field_name, x.value)),
            file,
        )
        if len(files) != 1:
            raise ValueError("Expected one G-code file")
        files[0].file_object.seek(0)
        data = files[0].file_object.read(LIMIT + 1)
    finally:
        for item in files:
            item.close()
    # The opt-in Studio patch uses print=true for local review. No slicer
    # request can initiate a transfer. There is no print endpoint.
    choices = [value for key, value in fields if key == b"print"]
    if (
        len(data) > LIMIT
        or not (choices == [b"false"] or (patched and choices == [b"true"]))
        or any(k != b"print" and (k, v) != (b"path", b"") for k, v in fields)
    ):
        raise ValueError("Use Upload only, no folder.")
    return data


class Bridge:
    def __init__(self, config, key, patched_key):
        if (
            not all(re.fullmatch("[0-9a-f]{64}", k) for k in (key, patched_key))
            or key == patched_key
        ):
            raise ValueError("Expected separate local keys")
        self.config = config
        self.host = f"127.0.0.1:{config.port}"
        self.key, self.patched_key = key, patched_key
        self.job_lock = threading.Lock()
        self.pending = None
        self.storage = None
        if config.allow_upload:
            self.storage = Moonraker(
                dict(url=f"http://{lan(config.address)}:7125", key_env=config.key_env),
                config.layout,
            )

    def current(self):
        if self.pending and time.time() - self.pending.created > 1800:
            self.pending = None
        return self.pending

    def store(self, uid, bay):
        # User confirms a single reviewed slice and bay. Storage never starts a job.
        with self.job_lock:
            job = self.current()
            if (
                not self.storage
                or not job
                or job.uid != uid
                or job.transfer
                or not job.data
            ):
                raise ValueError("Cannot transfer this job")
            slots = read_printer(self.config)["slots"]
            if job.display(slots)["matches"] != [bay]:
                raise ValueError("Inventory changed or ambiguous")
            state = self.storage._request(
                "GET", "/printer/objects/query?webhooks&print_stats&virtual_sdcard"
            )["status"]
            queue = self.storage._request("GET", "/server/job_queue/status")
            if (
                state["webhooks"]["state"] != "ready"
                or state["virtual_sdcard"]["is_active"] is not False
                or state["print_stats"]["state"]
                not in ("standby", "complete", "cancelled")
                or queue["queued_jobs"] != []
                or queue["queue_state"] != "paused"
            ):
                raise ValueError(
                    "Storage requires an idle printer with paused empty queue"
                )
            name = f"K2-{job.uid}.gcode"
            job.transfer = (
                "Transfer unconfirmed. Check printer files before retrying. " + name
            )
            data, job.data = job.data, b""
            self.storage.upload(name, data)
            job.transfer = (
                "Stored " + name + ". Verify the bay at the printer before printing."
            )


def handler(bridge):
    class Device(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, code, result, mime="application/json"):
            body = result if isinstance(result, bytes) else json.dumps(result).encode()
            self.send_response(code)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'",
            )
            self.end_headers()
            self.wfile.write(body)

        def allowed(self, api=False):
            if self.headers.get_all("Host") != [bridge.host]:
                return False
            origin = self.headers.get("Origin", "http://" + bridge.host)
            if origin != "http://" + bridge.host:
                return False
            if api:
                if len(self.headers.get_all("X-Api-Key", [])) != 1:
                    return False
                key = self.headers.get("X-Api-Key", "")
                return key.isascii() and (
                    secrets.compare_digest(key, bridge.key)
                    or secrets.compare_digest(key, bridge.patched_key)
                )
            return self.headers.get("X-K2-Device") == "1"

        def do_GET(self):
            path = urlsplit(self.path).path
            if self.headers.get_all("Host") != [bridge.host]:
                return self.reply(403, {})
            if path in ("/", "/device.js"):
                filename, mime = (
                    ("device.html", "text/html")
                    if path == "/"
                    else ("device.js", "text/javascript")
                )
                return self.reply(
                    200, (BASE / filename).read_bytes(), mime + "; charset=utf-8"
                )
            if not self.allowed(api=path != "/status"):
                return self.reply(403, {})
            if path == "/api/version":
                return self.reply(
                    200,
                    dict(
                        api="0.1", server="1.10.0", text="OctoPrint (K2 local review)"
                    ),
                )
            if path not in ("/status", "/zmod/v1/filaments"):
                return self.reply(404, {})
            try:
                data = read_printer(bridge.config)
                if path != "/status":
                    return self.reply(200, sync(bridge.config, data["slots"]))
                with bridge.job_lock:
                    job = bridge.current()
                    data.update(
                        machine=bridge.config.preset, storage=bridge.config.allow_upload
                    )
                    data["review"] = job.display(data["slots"]) if job else None
            except Exception:
                return self.reply(
                    409,
                    dict(error="Could not verify configured CFS units and presets."),
                )
            return self.reply(200, data)

        def do_POST(self):
            match = re.fullmatch("/store/([a-f0-9]{24})/([12][A-D])", self.path)
            if match and self.allowed():
                try:
                    bridge.store(*match.groups())
                except Exception:
                    return self.reply(
                        409,
                        dict(
                            error="Storage unconfirmed. Check inventory, queue and printer files."
                        ),
                    )
                return self.reply(200, dict(ok=True))
            if self.path.startswith("/discard/") and self.allowed():
                with bridge.job_lock:
                    job = bridge.current()
                    if not job or self.path != "/discard/" + job.uid:
                        return self.reply(409, {})
                    bridge.pending = None
                return self.reply(200, {"ok": True})
            if (
                self.path != "/api/files/local"
                or not self.allowed(api=True)
                or self.headers.get("Origin")
            ):
                return self.reply(403, {})
            try:
                if (
                    self.headers.get("Transfer-Encoding")
                    or self.headers.get_content_type() != "multipart/form-data"
                    or len(self.headers.get_all("Content-Length", [])) != 1
                    or not 0 < int(self.headers["Content-Length"]) <= LIMIT + 65536
                ):
                    return self.reply(413, {})
                blob = multipart(
                    self.headers,
                    self.rfile,
                    secrets.compare_digest(
                        self.headers.get("X-Api-Key", ""), bridge.patched_key
                    ),
                )
            except Exception:
                return self.reply(
                    400, dict(error="Choose Upload only, one .gcode and no folder.")
                )
            with bridge.job_lock:
                if bridge.current():
                    return self.reply(
                        409, dict(error="Clear the current review in Device.")
                    )
                try:
                    job = inspect(bridge.config, blob)
                except (ValueError, IndexError):
                    return self.reply(
                        422, dict(error="Check machine, tool and filament preset.")
                    )
                bridge.pending = job
            name = "K2-" + job.digest[:12] + ".gcode"
            return self.reply(
                201,
                dict(
                    done=True,
                    files={"local": dict(name=name, path=name)},
                    destination="Local review only. Nothing sent to printer.",
                ),
            )

    return Device


class Server(ThreadingHTTPServer):
    def get_request(self):
        conn, addr = super().get_request()
        conn.settimeout(60)
        return conn, addr

    def service_actions(self):
        if self.bridge.job_lock.acquire(blocking=False):
            try:
                self.bridge.current()
            finally:
                self.bridge.job_lock.release()


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("config", type=Path)
    cli.add_argument("--launchd", action="store_true")
    args = cli.parse_args()
    cfg = Config.read(args.config)
    lan(cfg.address)
    plain = local_key(f"k2-{cfg.port}-stock")
    patched = local_key(f"k2-{cfg.port}-patched")
    bridge = Bridge(cfg, plain.read_text().strip(), patched.read_text().strip())
    if args.launchd:
        from macos_socket import run

        run(cfg.port, bridge, handler(bridge))
        return
    with Server(("127.0.0.1", cfg.port), handler(bridge)) as server:
        server.bridge = bridge
        print(
            f"Device http://{bridge.host}/   Stock key file {plain}   Modified Studio key file {patched}",
            flush=True,
        )
        server.serve_forever()


if __name__ == "__main__":
    main()
