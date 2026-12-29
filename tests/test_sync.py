# SPDX-License-Identifier: AGPL-3.0-only
import json
import unittest

from zmod_studio.drivers import Layout, Slot, Snapshot
from zmod_studio.sync import sync_payload

HEADS = Layout("heads", 4)
PROFILES = {"ASA": "Generic ASA @FF C5 Pro", "PLA": "Generic PLA @FF C5 Pro"}


def empty(number):
    return Slot(number, False)


def snapshot(*slots, ready=True, state="standby"):
    return Snapshot(ready, state, slots)


def heads(second, **kwargs):
    return snapshot(empty(1), second, empty(3), empty(4), **kwargs)


class SyncTests(unittest.TestCase):
    def test_every_slot_keeps_its_position(self):
        status = snapshot(
            empty(1),
            Slot(2, True, "asa", "#abcdef"),
            Slot(3, False, "PETG", "#000000"),
            Slot(4, True, "PLA", "#112233"),
        )
        result = sync_payload(HEADS, status, PROFILES)
        blank = {"loaded": False, "material": "", "color": "", "preset": ""}
        self.assertEqual(
            result,
            {
                "version": 1,
                "slots": [
                    {"number": 1, **blank},
                    {"number": 2, "loaded": True, "material": "ASA",
                     "color": "#ABCDEF", "preset": "Generic ASA @FF C5 Pro"},
                    {"number": 3, **blank},
                    {"number": 4, "loaded": True, "material": "PLA",
                     "color": "#112233", "preset": "Generic PLA @FF C5 Pro"},
                ],
            },
        )
        self.assertEqual(json.loads(json.dumps(result)), result)

    def test_reading_does_not_require_idle(self):
        status = heads(Slot(2, True, "PLA", "#112233"), ready=False, state="printing")
        self.assertTrue(sync_payload(HEADS, status, PROFILES)["slots"][1]["loaded"])

    def test_single_and_sixteen_inputs(self):
        single = sync_payload(Layout("single", 1), snapshot(empty(1)), {})
        self.assertEqual(len(single["slots"]), 1)
        status = snapshot(*(empty(n) for n in range(1, 17)))
        result = sync_payload(Layout("ifs", 16), status, {})
        self.assertEqual([s["number"] for s in result["slots"]], list(range(1, 17)))

    def test_unusable_loaded_slot(self):
        for material, color in (
            ("", "#112233"),
            ("?", "#112233"),
            (" PLA", "#112233"),
            (None, "#112233"),
            ("PETG", "#112233"),
            ("PLA-CF", "#112233"),
            ("PLA", ""),
            ("PLA", "112233"),
            ("PLA", "#11223344"),
            ("PLA", None),
        ):
            with self.subTest(material=material, color=color), self.assertRaises(ValueError):
                sync_payload(HEADS, heads(Slot(2, True, material, color)), PROFILES)

    def test_unusable_profile(self):
        status = heads(Slot(2, True, "PLA", "#112233"))
        for profiles in ({}, {"pla": "Generic PLA"}, {"PLA": ""}, {"PLA": " x"}, {"PLA": 3}, None):
            with self.subTest(profiles=profiles), self.assertRaises(ValueError):
                sync_payload(HEADS, status, profiles)

    def test_loaded_must_be_boolean(self):
        for loaded in (None, 1, "yes"):
            with self.subTest(loaded=loaded), self.assertRaises(ValueError):
                sync_payload(HEADS, heads(Slot(2, loaded)), PROFILES)

    def test_bad_inventory(self):
        for status in (
            None,
            snapshot(empty(1), empty(2), empty(3)),
            snapshot(empty(2), empty(1), empty(3), empty(4)),
            snapshot(empty(1), empty(1), empty(3), empty(4)),
            snapshot(None, None, None, None),
            Snapshot(True, "standby", None),
        ):
            with self.subTest(status=status), self.assertRaises(ValueError):
                sync_payload(HEADS, status, PROFILES)


if __name__ == "__main__":
    unittest.main()
