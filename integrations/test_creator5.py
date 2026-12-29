# SPDX-License-Identifier: AGPL-3.0-only
import base64
import json
import unittest
from unittest.mock import patch
from creator5 import StudioBridge, ERROR
from zmod_studio.drivers import layout_for
from test_host import Fake, JOB


class CreatorTest(unittest.TestCase):
    def setUp(self):
        self.fake = Fake()
        cfg = dict(preset="Test printer", profiles={"ASA": "Generic ASA"}, allow_print=True)
        self.bridge = StudioBridge(cfg, dict(printer_ip="127.0.0.1", serial="test", check_code="test"),
                                   backend=(layout_for("c5-pro"), self.fake))
        self.detail = {"model": "Creator 5 Pro", "status": "ready", "matlStationInfo": {"slotInfos": [
            {"slotId": 2, "materialName": "ASA", "materialColor": "#122333", "hasFilament": True}]}}
        self.bridge.detail = lambda **kwargs: self.detail
        self.send = patch.object(self.bridge.printer, "_send", return_value={"code": 0}).start()
        self.addCleanup(patch.stopall)

    def submit(self):
        self.bridge.submit("test.gcode", JOB, True)
        self.send.assert_not_called()
        self.assertFalse(self.fake.uploads)
        return self.bridge.pending.id

    def test_exact_slot_and_no_retry(self):
        uid = self.submit()
        self.bridge.start_pending(uid, {"1": 2}, True)
        url, headers, payload = self.send.call_args.args
        self.assertEqual(url, "/uploadGcode")
        self.assertIn(JOB, payload)
        headers = dict(headers)
        self.assertEqual(headers["printNow"], "true")
        self.assertEqual(headers["gcodeToolCnt"], "1")
        self.assertEqual(json.loads(base64.b64decode(headers["materialMappings"]))[0]["slotId"], 2)
        with self.assertRaises(ERROR):
            self.bridge.start_pending(uid, {"1": 2}, True)
        self.send.assert_called_once()

    def test_busy_changed_or_unloaded(self):
        uid = self.submit()
        with self.assertRaises(ERROR):
            self.bridge.start_pending(uid, {"1": 1}, True)
        self.detail["status"] = "heating"
        with self.assertRaises(ERROR):
            self.bridge.start_pending(uid, {"1": 2}, True)
        self.detail["status"] = "ready"
        self.fake.loaded = False
        with self.assertRaises(ERROR):
            self.bridge.start_pending(uid, {"1": 2}, True)
        self.send.assert_not_called()

    def test_no_second_job(self):
        uid = self.submit()
        with self.assertRaises(ERROR):
            self.submit()
        self.assertEqual(self.bridge.pending.id, uid)

    def test_wrong_host_and_color(self):
        for blob in [JOB.replace(b"Test printer", b"Other"), JOB.replace(b"122333", b"222333")]:
            with self.assertRaises(ERROR):
                self.bridge.submit("other.gcode", blob, True)
        self.send.assert_not_called()

    def test_lost_ack(self):
        uid = self.submit()
        self.send.side_effect = ERROR("timeout")
        for _ in range(2):
            with self.assertRaises(ERROR):
                self.bridge.start_pending(uid, {"1": 2}, True)
        self.send.assert_called_once()

    def test_storage_only(self):
        self.bridge.config["allow_upload"] = True
        self.bridge.submit("local.gcode", JOB, False)
        self.assertEqual(self.fake.uploads[0][1], JOB)
        self.assertIsNone(self.bridge.pending)
        self.send.assert_not_called()
