"""Offline driver checks. Run with the k2 extra installed."""

import copy
import io
import unittest
from pathlib import Path
from unittest.mock import patch

from k2 import Config, Review, inspect, inventory, multipart, sync

EXAMPLE = Path(__file__).with_name("example.toml")


def sample():
    def bay(box, index):
        name, material, color = (
            ("Panchroma PLA Matte", "PLA", "#0ff6600")
            if box == 1
            else ("eSUN PETG+HS", "PETG", "#03399cc")
        )
        if index != 2:
            return dict(id=index, state=0)
        return dict(id=index, state=1, name=name, type=material, color=color)

    return [dict(id=0, type=1)] + [
        dict(id=n, type=0, state=1, materials=[bay(n, i) for i in reversed(range(4))])
        for n in (2, 1)
    ]


class K2Test(unittest.TestCase):
    def setUp(self):
        self.config = Config.read(EXAMPLE)
        self.status = dict(model="F008", cfsConnect=1)
        self.boxes = sample()
        self.slots = inventory(self.config, self.status, self.boxes)

    def test_order(self):
        data = sync(self.config, self.slots)
        self.assertEqual(data["machine"], self.config.preset)
        self.assertEqual([x["number"] for x in data["slots"] if x["loaded"]], [3, 7])
        self.assertEqual([s["bay"] for s in self.slots if s["loaded"]], ["1C", "2C"])
        self.assertEqual(self.slots[6]["color"], "#3399CC")

    def test_unverified(self):
        for field, value in (("model", "F012"), ("cfsConnect", 0)):
            with self.assertRaises(ValueError):
                inventory(self.config, self.status | {field: value}, self.boxes)
        for case in ("missing", "duplicate", "offline", "bad_color"):
            boxes = copy.deepcopy(self.boxes)
            if case == "missing":
                boxes.pop()
            if case == "duplicate":
                boxes[2]["id"] = 2
            if case == "offline":
                boxes[1]["state"] = 0
            if case == "bad_color":
                boxes[2]["materials"][1]["color"] = "#invalid"
            with self.assertRaises(ValueError):
                inventory(self.config, self.status, boxes)

    def test_exact_preset(self):
        self.boxes[2]["materials"][1]["name"] = "Other PLA"
        with self.assertRaises(ValueError):
            sync(self.config, inventory(self.config, self.status, self.boxes))

    def test_review_never_silently_moves_a_slot(self):
        job = Review(
            0, "id", "PLA", "#FF6600", "Panchroma PLA Matte @K2Plus", "digest", 3
        )
        self.assertEqual(job.display(self.slots)["matches"], ["1C"])
        self.slots[1] = dict(self.slots[2], number=2, bay="1B")
        self.slots[2]["color"] = "#FFFFFF"
        self.assertEqual(job.display(self.slots)["matches"], [])
        job.position = None
        self.assertEqual(job.display(self.slots)["matches"], ["1B"])
        self.slots[2]["color"] = "#FF6600"
        self.assertEqual(job.display(self.slots)["matches"], ["1B", "1C"])

    def test_one_used_filament_only(self):
        with patch(
            "k2.inspect_gcode",
            return_value={"tools": [0, 1], "materials": ["PLA", "PETG"]},
        ):
            with self.assertRaises(ValueError):
                inspect(self.config, b"rejected")

    def test_local_upload_modes(self):
        def parse(flag, patched):
            body = (
                b'--test\r\nContent-Disposition: form-data; name="print"\r\n\r\n'
                + flag
                + b'\r\n--test\r\nContent-Disposition: form-data; name="file"; filename="token.gcode"\r\n\r\nsample\r\n--test--\r\n'
            )
            return multipart(
                {
                    "Content-Length": str(len(body)),
                    "Content-Type": "multipart/form-data; boundary=test",
                },
                io.BytesIO(body),
                patched,
            )

        self.assertEqual(parse(b"false", False), b"sample")
        self.assertEqual(parse(b"true", True), b"sample")
        with self.assertRaises(ValueError):
            parse(b"true", False)


if __name__ == "__main__":
    unittest.main()
