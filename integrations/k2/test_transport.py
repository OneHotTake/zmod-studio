# SPDX-License-Identifier: AGPL-3.0-only
"""Synthetic CFS and loopback tests. No real printer connections."""

import dataclasses
import hashlib
import json
import secrets
import threading
import time
import unittest
from unittest.mock import patch

import httpx
import k2
from test_k2 import EXAMPLE, sample


class Adapter(unittest.TestCase):
    def setUp(self):
        self.cfg = dataclasses.replace(k2.Config.read(EXAMPLE), address="10.0.0.1")
        self.boxes = sample()
        self.status = dict(model="F008", cfsConnect=1)
        self.slots = k2.inventory(self.cfg, self.status, self.boxes)
        self.plain = secrets.token_hex(32)
        self.modified = secrets.token_hex(32)
        self.bridge = k2.Bridge(self.cfg, self.plain, self.modified)
        self.data = b"simulated slice"
        self.job = k2.Review(
            time.time(),
            secrets.token_hex(12),
            "PLA",
            "#FF6600",
            "Panchroma PLA Matte @K2Plus",
            hashlib.sha256(self.data).hexdigest(),
            3,
            self.data,
        )

    def test_example_presets_and_slice(self):
        files = [
            json.loads(path.read_text())
            for path in (EXAMPLE.parent / "presets").glob("*.json")
        ]
        presets = {p["name"]: p for p in files}
        machine = presets[self.cfg.preset]
        self.assertEqual(machine["nozzle_diameter"], ["0.4"])
        self.assertFalse(machine.get("printhost_apikey"))
        self.assertIn(machine["default_print_profile"], presets)
        for grades in self.cfg.profiles.values():
            for filament in grades.values():
                self.assertIn(self.cfg.preset, presets[filament]["compatible_printers"])
        blob = f"""; BambuStudio 02.09.02.65
; printer_settings_id = {self.cfg.preset}
; filament: 3
; gcode_flavor = klipper
; filament_type = PLA;PLA;PLA
; filament_settings_id = filler;filler;{self.job.preset}
; filament_colour = #111111;#222222;#FF6600FF
T2
M104 S210 T0
M83
G1 X10 Y12 E.12
""".encode()
        job = k2.inspect(self.cfg, blob)
        self.assertEqual(job.display(self.slots)["matches"], ["1C"])
        self.assertFalse(job.data)
        with self.assertRaises(ValueError):
            k2.inspect(self.cfg, blob.replace(b"S210 T0", b"S210 T2"))

    def test_two_grades(self):
        self.cfg.profiles["PLA"]["Another PLA"] = "Another @K2Plus"
        self.boxes[2]["materials"][0] = dict(
            id=3, state=1, name="Another PLA", color="#223344", type="PLA"
        )
        slots = k2.inventory(self.cfg, self.status, self.boxes)
        synced = k2.sync(self.cfg, slots)["slots"]
        self.assertEqual(synced[2]["preset"], self.job.preset)
        self.assertEqual(synced[3]["preset"], "Another @K2Plus")

    def test_one_box(self):
        single = dataclasses.replace(self.cfg, boxes=1)
        slots = k2.inventory(single, self.status, self.boxes[2:])
        self.assertEqual(len(k2.sync(single, slots)["slots"]), 4)
        with self.assertRaises(ValueError):
            k2.inventory(single, self.status, self.boxes)

    def test_review_only_default(self):
        self.bridge.pending = self.job
        with self.assertRaises(ValueError):
            self.bridge.store(self.job.uid, "1C")
        self.job.created -= 1801
        self.assertIsNone(self.bridge.current())

    def test_local_print_is_review_only(self):
        with k2.Server(("127.0.0.1", 0), k2.handler(self.bridge)) as http:
            http.bridge = self.bridge
            self.bridge.host = "127.0.0.1:" + str(http.server_port)
            thread = threading.Thread(
                target=http.serve_forever, args=(0.02,), daemon=True
            )
            thread.start()
            try:
                with (
                    httpx.Client(
                        base_url="http://" + self.bridge.host, trust_env=False
                    ) as api,
                    patch("k2.inspect", return_value=self.job),
                    patch("k2.read_printer", return_value={"slots": self.slots}),
                ):
                    self.assertEqual(api.get("/status").status_code, 403)
                    stock = {"X-Api-Key": self.plain}
                    modified = {"X-Api-Key": self.modified}
                    device = {"X-K2-Device": "1"}
                    path = "/api/files/local"
                    args = dict(
                        data={"print": "true"},
                        files={"file": ("plate.gcode", self.data)},
                    )
                    self.assertEqual(
                        api.post(path, headers=stock, **args).status_code, 400
                    )
                    self.assertEqual(
                        api.post(path, headers=modified, **args).status_code, 201
                    )
                    self.assertEqual(
                        api.post(path, headers=modified, **args).status_code, 409
                    )
                    self.assertEqual(
                        api.get("/status", headers=device).json()["review"]["matches"],
                        ["1C"],
                    )
                    self.assertEqual(
                        api.post(
                            "/store/" + self.job.uid + "/1C", headers=device
                        ).status_code,
                        409,
                    )
                    self.assertEqual(
                        api.post(
                            "/discard/" + self.job.uid, headers=device
                        ).status_code,
                        200,
                    )
                    self.assertIsNone(self.bridge.pending)
            finally:
                http.shutdown()
                thread.join()

    def storage(self):
        cfg = dataclasses.replace(self.cfg, allow_upload=True)
        bridge = k2.Bridge(cfg, self.plain, self.modified)
        bridge.pending = self.job
        bridge.storage.client.close()
        self.uploads = []
        self.queue = "paused"
        self.reject = False

        def simulate(req):
            if req.url.path == "/printer/objects/query":
                result = dict(
                    status=dict(
                        webhooks=dict(state="ready"),
                        print_stats=dict(state="standby"),
                        virtual_sdcard=dict(is_active=False),
                    )
                )
            elif req.url.path == "/server/job_queue/status":
                result = dict(queued_jobs=[], queue_state=self.queue)
            elif req.url.path == "/server/files/directory":
                result = dict(files=[], disk_usage=dict(free=1024**3))
            else:
                self.assertEqual(
                    (req.method, req.url.path), ("POST", "/server/files/upload")
                )
                self.assertIn(b'name="print"\r\n\r\nfalse', req.content)
                self.assertIn(self.job.digest.encode(), req.content)
                self.uploads.append(req.url.path)
                if self.reject:
                    raise httpx.ReadTimeout("uncertain")
                result = dict(
                    item=dict(
                        path="K2-" + self.job.uid + ".gcode",
                        root="gcodes",
                        size=len(self.data),
                    ),
                    print_started=False,
                    print_queued=False,
                )
            return httpx.Response(200, json={"result": result})

        bridge.storage.client = httpx.Client(
            base_url="http://test.invalid", transport=httpx.MockTransport(simulate)
        )
        self.addCleanup(bridge.storage.client.close)
        return bridge

    def test_no_implicit_retry(self):
        bridge = self.storage()
        self.reject = True
        with patch("k2.read_printer", return_value={"slots": self.slots}):
            for _ in range(2):
                with self.assertRaises(ValueError):
                    bridge.store(self.job.uid, "1C")
        self.assertEqual(len(self.uploads), 1)
        self.assertIn("unconfirmed", self.job.transfer)

    def test_storage_revalidates(self):
        bridge = self.storage()
        with patch("k2.read_printer", return_value={"slots": self.slots}):
            for uid, bay in [("stale", "1C"), (self.job.uid, "2C")]:
                with self.assertRaises(ValueError):
                    bridge.store(uid, bay)
            self.queue = "ready"
            with self.assertRaises(ValueError):
                bridge.store(self.job.uid, "1C")
            self.queue = "paused"
            self.slots[2]["color"] = "#AAAAAA"
            with self.assertRaises(ValueError):
                bridge.store(self.job.uid, "1C")
            self.assertEqual(self.uploads, [])
            self.slots[2]["color"] = self.job.color
            bridge.store(self.job.uid, "1C")
            self.assertTrue(self.job.transfer.startswith("Stored "))
            self.assertEqual(len(self.uploads), 1)
