import hashlib
import io
import secrets
import unittest

import httpx

from zmod_studio.drivers import Slot, Snapshot, layout_for, problems
from zmod_studio.host import create_app
from zmod_studio.moonraker import Moonraker, read_slots

URL = "http://127.0.0.1:8180"
JOB = b"""; BambuStudio 02.09.02.65
; printer_settings_id = Test printer
; filament: 2
; gcode_flavor = klipper
; filament_type = PLA;ASA
; filament_colour = #101010;#122333FF
T1
M104 S250 T1
M83
G1 X10 Y12 E.12
"""


class Fake:
    def __init__(self):
        self.uploads = []
        self.state = "standby"
        self.loaded = True
        self.fail = False

    def snapshot(self):
        slots = tuple(
            Slot(i, i == 2 and self.loaded, "ASA", "#122333") for i in range(1, 5)
        )
        return Snapshot(True, self.state, slots)

    def upload(self, name, data):
        self.uploads.append((name, data))
        if self.fail:
            raise TimeoutError


class HostTest(unittest.TestCase):
    def setUp(self):
        self.fake = Fake()
        self.config = {
            "model": "c5-pro",
            "preset": "Test printer",
            "allow_upload": True,
        }
        self.api = {"X-Api-Key": secrets.token_hex(30)}
        self.ui = {"X-Studio": "1"}
        self.start()

    def start(self):
        self.client = create_app(
            self.config,
            self.api["X-Api-Key"],
            backend=(layout_for("c5-pro"), self.fake),
        ).test_client()

    def stage(self, job=JOB, flag="false", path="", name="job.gcode"):
        return self.client.post(
            "/api/files/local",
            base_url=URL,
            headers=self.api,
            data={"file": (io.BytesIO(job), name), "print": flag, "path": path},
        )

    def read(self):
        return self.client.get("/status", base_url=URL, headers=self.ui).get_json()

    def paired_job(self):
        self.assertEqual(self.stage().status_code, 201)
        self.assertEqual(
            self.client.post("/login", base_url=URL, headers=self.api).status_code, 200
        )
        return self.read()["job"]["id"]

    def act(self, uid, action="upload"):
        return self.client.post(
            f"/jobs/{uid}/{action}", base_url=URL, headers=self.ui
        ).status_code

    def test_native_sync(self):
        self.config["profiles"] = {"ASA": "Test ASA"}
        self.start()
        self.assertEqual(self.client.get("/zmod/v1/filaments", base_url=URL).status_code, 401)
        res = self.client.get("/zmod/v1/filaments", base_url=URL, headers=self.api)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json["machine"], self.config["preset"])
        self.assertEqual(res.json["slots"][1]["preset"], "Test ASA")
        self.assertFalse(self.fake.uploads)

    def test_device(self):
        self.assertIn(b"Z-Mod Studio", self.client.get("/", base_url=URL).data)
        self.assertEqual(
            self.client.get("/status", base_url=URL, headers=self.ui).status_code, 401
        )
        self.assertEqual(self.client.get("/api/version", base_url=URL).status_code, 401)
        self.assertEqual(
            self.client.get("/api/version", base_url=URL, headers=self.api).json["api"],
            "0.1",
        )
        self.assertEqual(
            self.client.get(
                "/api/version", base_url="http://other.invalid", headers=self.api
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                "/login",
                base_url=URL,
                headers={**self.api, "Origin": "https://other.invalid"},
            ).status_code,
            403,
        )

    def test_no_start_or_untrusted_files(self):
        for kw in (
            {"flag": "true"},
            {"path": "folder"},
            {"name": "file.3mf"},
            {"job": JOB.replace(b"T1", b"T4")},
            {"job": JOB + b"M639 A==\n"},
            {"job": JOB + b"SAVE_CONFIG\n"},
            {"job": JOB.replace(b"Test printer", b"Other")},
        ):
            self.assertGreaterEqual(self.stage(**kw).status_code, 400)
        self.assertFalse(self.fake.uploads)

    def test_double_send_and_same_bytes(self):
        uid = self.paired_job()
        self.assertEqual(self.read()["issues"], [])
        self.assertEqual(self.stage().status_code, 409)
        self.assertFalse(self.fake.uploads)
        self.assertEqual(self.act(uid), 200)
        self.assertEqual(self.act(uid), 403)
        self.assertEqual(self.read()["job"]["phase"], "uploaded")
        self.assertEqual(self.fake.uploads[0][1], JOB)
        self.assertEqual(len(self.fake.uploads), 1)
        self.assertEqual(self.act(uid, "discard"), 200)
        self.assertEqual(self.act(uid), 409)

    def test_read_only(self):
        self.config["allow_upload"] = False
        self.start()
        self.assertEqual(self.act(self.paired_job()), 403)
        self.assertFalse(self.fake.uploads)

    def test_refresh_before_send(self):
        uid = self.paired_job()
        for state in ("printing", "paused", "error", "unknown"):
            self.fake.state = state
            self.assertEqual(self.act(uid), 409)
        self.fake.state = "complete"
        self.fake.loaded = False
        self.assertEqual(self.act(uid), 409)
        self.assertFalse(self.fake.uploads)

    def test_ambiguous_upload(self):
        uid = self.paired_job()
        self.fake.fail = True
        self.assertEqual(self.act(uid), 502)
        self.assertEqual(self.act(uid), 403)
        self.assertEqual(self.read()["job"]["phase"], "unconfirmed")
        self.assertEqual(len(self.fake.uploads), 1)


class BackendTest(unittest.TestCase):
    def test_inventory(self):
        for model in ("ad5m", "ad5m-pro", "ad5x", "c5", "c5-pro"):
            for n in (1, 4, 8, 12, 16) if model == "ad5x" else (None,):
                layout = layout_for(model, n)
                if layout.kind == "single":
                    self.assertFalse(read_slots(layout, {})[0].loaded)
                    continue
                data = {
                    "zmod_color": {
                        "color_limit": layout.count,
                        "ifs": model == "ad5x",
                        "slots": [
                            {
                                "ID": str(i),
                                "hasFilament": i == 2,
                                "Material": "ASA",
                                "HEX": "122333",
                            }
                            for i in range(layout.count, 0, -1)
                        ],
                    }
                }
                slots = read_slots(layout, data)
                self.assertEqual([s.number for s in slots if s.loaded], [2])
                data["AFC_lane lane2"] = {"prep": True, "load": False}
                self.assertFalse(read_slots(layout, data)[1].loaded)
                data["zmod_color"]["slots"].pop()
                with self.assertRaises(ValueError):
                    read_slots(layout, data)

    def test_status_and_mapping(self):
        def handle(req):
            self.assertEqual(req.method, "GET")
            if req.url.path.endswith("list"):
                result = {
                    "objects": [
                        "gcode_macro ZFLASH",
                        "gcode_macro _PRINT_FILE",
                        "webhooks",
                        "virtual_sdcard",
                        "print_stats",
                        "zmod_color",
                        "extruder",
                    ]
                }
            else:
                result = {
                    "status": {
                        "webhooks": {"state": "ready"},
                        "virtual_sdcard": {"is_active": False},
                        "print_stats": {"state": "standby"},
                        "extruder": {"temperature": 25.2},
                        "zmod_color": {
                            "color_limit": 4,
                            "slots": [
                                {
                                    "ID": n,
                                    "hasFilament": n == 2,
                                    "Material": "ASA",
                                    "HEX": "122333",
                                }
                                for n in range(1, 5)
                            ],
                        },
                    }
                }
            return httpx.Response(200, json={"result": result})

        layout = layout_for("c5")
        snap = Moonraker(
            {"url": "http://printer.invalid"}, layout, httpx.MockTransport(handle)
        ).snapshot()
        job = {"tools": [1], "materials": ["", "ASA"], "colors": ["", "#122333"]}
        self.assertEqual(problems(job, layout, snap), [])
        job["materials"][1] = "ABS"
        self.assertTrue(problems(job, layout, snap))

    def test_storage_only_opt_in(self):
        layout = layout_for("ad5m")
        cfg = {"url": "http://printer.invalid"}
        queue = {"queue_state": "paused", "queued_jobs": []}
        status = {
            "webhooks": {"state": "ready"},
            "virtual_sdcard": {"is_active": True},
            "print_stats": {"state": "printing"},
        }

        def handle(req):
            self.assertEqual(req.method, "GET")
            data = {
                "/printer/objects/list": {
                    "objects": [
                        "gcode_macro ZFLASH",
                        "gcode_macro _PRINT_FILE",
                        *status,
                    ]
                },
                "/printer/objects/query": {"status": status},
                "/server/job_queue/status": queue,
            }
            return httpx.Response(200, json={"result": data[req.url.path]})

        def blocked():
            snap = Moonraker(cfg, layout, httpx.MockTransport(handle)).snapshot()
            return bool(problems({}, layout, snap))

        self.assertTrue(blocked())
        cfg["allow_storage_during_print"] = True
        self.assertFalse(blocked())
        queue["queued_jobs"] = [{}]
        self.assertTrue(blocked())
        queue.update(queued_jobs=[], queue_state="ready")
        self.assertTrue(blocked())
        status["print_stats"]["state"] = "paused"
        self.assertTrue(blocked())

    def test_upload_contract(self):
        def handle(req):
            if req.method == "GET" and req.url.path == "/server/files/directory":
                return httpx.Response(
                    200,
                    json={"result": {"files": [], "disk_usage": {"free": 4000000000}}},
                )
            self.assertEqual(
                (req.method, req.url.path), ("POST", "/server/files/upload")
            )
            self.assertIn(b'name="print"\r\n\r\nfalse', req.content)
            self.assertIn(hashlib.sha256(JOB).hexdigest().encode(), req.content)
            self.assertIn(JOB, req.content)
            self.assertNotIn(b'name="print"\r\n\r\ntrue', req.content)
            return httpx.Response(
                201,
                json={
                    "item": {"path": "test.gcode", "root": "gcodes", "size": len(JOB)},
                    "print_started": False,
                    "print_queued": False,
                },
            )

        d = Moonraker(
            {"url": "http://printer.invalid"},
            layout_for("ad5m"),
            httpx.MockTransport(handle),
        )
        d.upload("test.gcode", JOB)
        for filename in ("../x.gcode", "wrong.gcode", "bad.zip"):
            with self.assertRaises(ValueError):
                d.upload(filename, JOB)
