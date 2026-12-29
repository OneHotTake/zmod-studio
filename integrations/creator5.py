# SPDX-License-Identifier: AGPL-3.0-only
"""Creator 5 adapter for the pinned jhicken/flashforge-bambu-bridge checkout.
The Device page uses the Flashforge LAN API. Sync uses Z-Mod. Only the local
user's explicit Device confirmation can authorize a physical print.
"""
import base64
import json
import os
import re
import secrets
import sys
import tomllib
from http.server import ThreadingHTTPServer
from ipaddress import IPv4Address
from pathlib import Path
from urllib.parse import urlsplit

import ff_bridge as ff
from zmod_studio.__main__ import local_key
from zmod_studio.drivers import open_driver, problems
from zmod_studio.preflight import inspect_gcode
from zmod_studio.sync import sync_payload

ERROR = ff.PrinterError


def read_connection(config):
    path = Path(config["lan_preset"]).expanduser()
    if (path.is_symlink() or path.name != "Creator 5 Pro 0.4 LAN.json"
            or path.stat().st_mode & 0o022 or path.stat().st_uid != os.getuid()):
        raise ValueError("Check the designated local pairing preset")
    saved = json.loads(path.read_text(encoding="utf-8-sig"))
    ip = saved["print_host"].removeprefix("http://").removesuffix("/").removesuffix(":8898")
    if (not IPv4Address(ip).is_private or saved["host_type"] != "flashforge"
            or config["url"].rstrip("/") != f"http://{ip}:7125"):
        raise ValueError("Flashforge and Z-Mod must use the same LAN address")
    serial, code = saved["flashforge_serial_number"], saved["printhost_apikey"]
    if not serial or not code:
        raise ValueError("Incomplete local pairing")
    return dict(printer_ip=ip, serial=serial, check_code=code, printer_port=8898,
                listen_port=config["port"], api_key=local_key(config["port"]).read_text().strip(),
                leveling=True, confirm="always", open_confirm_window=False)


class MappedPrinter(ff.Creator5):
    def send_mapped(self, name, blob, mappings, leveling):
        # The factory upload endpoint receives a single atomic job request, as
        # in Flashforge's native client. Never acknowledge a busy bed or retry.
        token = "----ZMod" + secrets.token_hex(20)
        body = (f'--{token}\r\nContent-Disposition: form-data; name="gcodeFile"; filename="{name}"\r\n'
                'Content-Type: application/octet-stream\r\n\r\n').encode() + blob + f"\r\n--{token}--\r\n".encode()
        headers = [("serialNumber", self.cfg["serial"]), ("checkCode", self.cfg["check_code"]),
                   ("fileSize", str(len(blob))), ("printNow", "true"),
                   ("levelingBeforePrint", "true" if leveling else "false"),
                   ("flowCalibration", "false"), ("firstLayerInspection", "false"),
                   ("timeLapseVideo", "false"), ("useMatlStation", "true"),
                   ("gcodeToolCnt", str(len(mappings))),
                   ("materialMappings", base64.b64encode(json.dumps(mappings).encode()).decode()),
                   ("Content-Type", "multipart/form-data; boundary=" + token),
                   ("Accept", "application/json")]
        result = self._send("/uploadGcode", headers, body, timeout=120)
        if not isinstance(result, dict) or result.get("code") != 0:
            raise ERROR("Start unconfirmed. Check the printer before sending another job.")


class StudioBridge(ff.Bridge):
    def __init__(self, config, connection, backend=None):
        super().__init__(connection)
        self.printer = MappedPrinter(connection)
        self.config = config
        self.layout, self.driver = backend or open_driver(config)
        if self.layout.kind != "heads" or self.layout.count != 4:
            raise ValueError("This adapter requires a Creator 5 with four heads")

    def status(self):
        value = super().status()
        value["review_only"] = self.config.get("allow_print") is not True
        return value

    def follow_ip_change(self):
        return False

    def inventory(self):
        data = sync_payload(self.layout, self.driver.snapshot(), self.config["profiles"])
        data["machine"] = self.config["preset"]
        return data

    def validate(self, blob):
        try:
            report = inspect_gcode(blob, preset=self.config["preset"], tools=4, heaters=4)
            snap = self.driver.snapshot()
            issues = problems(report, self.layout, snap)
            if issues:
                raise ERROR(". ".join(issues) + ". Sync filaments and slice again.")
            detail = self.detail(max_age=0)
            if str(detail.get("status", "")).lower() not in ff.IDLE_STATES:
                raise ERROR("Check the printer screen. It is not ready.")
            if detail.get("model") not in ("Creator 5 Pro", "Creator 5"):
                raise ERROR("Unexpected printer model")
            info = ff.gcode_info(blob)
            if [f["tool"] for f in info["filaments"]] != report["tools"]:
                raise ERROR("Inconsistent tool declarations")
            slots = ff.slot_infos(detail)
            for i in report["tools"]:
                item = slots.get(i+1, {})
                if (item.get("hasFilament") is not True
                        or item.get("materialName", "").upper() != report["materials"][i].upper()
                        or not re.fullmatch("#?[A-Fa-f0-9]{6}(?:[A-Fa-f0-9]{2})?", item.get("materialColor") or "")
                        or ff.norm_colour(item["materialColor"]) != report["colors"][i][:7].upper()):
                    raise ERROR("Printer slot disagrees with Z-Mod or the slice. Sync and slice again.")
            return info, ff.build_mappings(blob, detail)
        except (ValueError, KeyError, IndexError, TypeError, OSError) as exc:
            raise ERROR("Check the Z-Mod connection, printer preset and exported G-code.") from exc

    def submit(self, filename, blob, start):
        if not filename.lower().endswith(".gcode") or not 0 < len(blob) <= 128 * 1024 ** 2:
            raise ERROR("Send plain G-code up to 128 MiB")
        with self.job_lock:
            if self.pending is not None:
                raise ERROR("Review or cancel the pending job in Device first.")
            info, mappings = self.validate(blob)
            name = ff.safe_filename(filename)[:-6] + "-" + secrets.token_hex(5) + ".gcode"
            if not start:
                if not self.config.get("allow_upload"):
                    raise ERROR("File storage is disabled.")
                try:
                    self.driver.upload(name, blob)
                except ValueError as exc:
                    raise ERROR("Storage unconfirmed. Check the printer file list.") from exc
                self.last_event = "Stored " + name
            else:
                ids = {m["toolId"]: m["slotId"] for m in mappings}
                self.pending = ff.PendingJob(name, blob, info, ids, {i: "match" for i in ids})
                self.last_event = "Review the sliced plate in Device."
            return name

    def discard_pending(self, job_id):
        with self.job_lock:
            return super().discard_pending(job_id)

    def start_pending(self, job_id, mapping, leveling):
        if self.config.get("allow_print") is not True:
            raise ERROR("Review mode. Printing disabled.")
        with self.job_lock:
            job = self.pending
            if not job or job.id != job_id or mapping != {str(k): v for k, v in job.mapping.items()}:
                raise ERROR("Job or head changed. Sync and slice again.")
            _, mappings = self.validate(job.blob)
            self.pending = None  # an uncertain network result must never be retried
            self.printer.send_mapped(job.name, job.blob, mappings, leveling)
            self.started[job.name] = [dict(f, slot=job.mapping[f["tool"]]) for f in job.info["filaments"]]
            self._detail = (None, 0.0)
            self.last_event = "Printer accepted " + job.name
            return self.last_event


def handler_for(bridge):
    class LocalDevice(ff.make_handler(bridge)):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if not self._host_ok():
                return self._send(403, "Forbidden")
            path = urlsplit(self.path).path
            if path == "/zmod/v1/filaments":
                if not self._api_key_ok():
                    return self._send(403, "Pair the local printer first")
                try:
                    return self._json(200, bridge.inventory())
                except (ValueError, OSError):
                    return self._json(409, {"error": "No usable inventory"})
            if path in ("/settings", "/settings/key", "/share.zip", "/discover"):
                return self._send(404, "Not available")
            return super().do_GET()

        def do_POST(self):
            try:
                length = int(self.headers.get("Content-Length", "-1"))
            except ValueError:
                length = -1
            if length < 0 or length > 128 * 1024 ** 2 + 65536:
                self.close_connection = True
                return self._send(413, "Invalid request size")
            path = urlsplit(self.path).path
            if path == "/api/files/local" and (not self._api_key_ok() or self.headers.get("Origin")):
                self.close_connection = True
                return self._send(403, "Use Bambu Studio")
            if path == "/settings":
                return self._send(403, "Configuration is local")
            if path != "/api/files/local":
                if (not self._same_origin() or self.headers.get("X-ZMod-Device") != "1"
                        or self.headers.get_content_type() != "application/json"):
                    return self._send(403, "Use the Device tab")
            if path.startswith("/action/") and bridge.config.get("allow_controls") is not True:
                return self._json(403, {"ok": False, "error": "Device controls disabled during testing"})
            return super().do_POST()

        def _job(self, action, body):
            if action == "start" and self._args(body).get("bedClear") is not True:
                return self._json(409, {"ok": False, "error": "Confirm the build plate is clear."})
            return super()._job(action, body)

    return LocalDevice


def main():
    config = tomllib.loads(Path(sys.argv[1]).read_text())
    bridge = StudioBridge(config, read_connection(config))
    if sys.argv[2:] == ["--launchd"]:
        from macos_socket import run
        return run(config["port"], bridge, handler_for(bridge))
    with ThreadingHTTPServer(("127.0.0.1", config["port"]), handler_for(bridge)) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
