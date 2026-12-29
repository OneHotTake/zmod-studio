# SPDX-License-Identifier: AGPL-3.0-only
import json
import unittest

from zmod_studio.preflight import inspect_gcode

PRESET = "Synthetic Z-Mod 0.4 nozzle"
MOVE = "M83\nG1 X10 Y10 E1\n"
COLOURS = "#FF0000;#00FF00;#0000FF;#00FFFF"
TYPES = "PLA;PLA;PLA;PLA"
SPARSE = (
    "M83\n"
    "M104 M S210 T3\n"
    "T1\n"
    "M109 S220 T1\n"
    "G1 X1 Y1 E.5\n"
    "T3\n"
    "G1 X2 Y2 E.5\n"
    "M104 S0 T1\n"
)


def sliced(body=MOVE, *, version="; BambuStudio 02.09.02.65", used=None, **overrides):
    meta = {
        "printer_settings_id": PRESET,
        "gcode_flavor": "klipper",
        "filament_colour": COLOURS,
        "filament_type": TYPES,
    }
    meta.update(overrides)
    lines = [version] if version else []
    if used is not None:
        lines.append("; filament: " + used)
    lines += ["; {} = {}".format(*item) for item in meta.items() if item[1] is not None]
    return ("\n".join(lines) + "\n" + body).encode("utf-8")


class PreflightTests(unittest.TestCase):
    def inspect(self, data, tools=4):
        return inspect_gcode(data, preset=PRESET, tools=tools)

    def assertRejected(self, data, tools=4):
        with self.assertRaises(ValueError):
            self.inspect(data, tools)

    def test_sparse_tools_keep_original_indices(self):
        result = self.inspect(sliced(SPARSE, used="2,4"))
        self.assertEqual(
            result,
            {
                "tools": [1, 3],
                "materials": TYPES.split(";"),
                "colors": COLOURS.split(";"),
                "preset": PRESET,
            },
        )
        json.dumps(result)

    def test_single_tool_is_implicit_t0(self):
        self.assertEqual(self.inspect(sliced(used="1"), tools=1)["tools"], [0])

    def test_single_tool_rejects_other_tools(self):
        for command in ("T1", "M104 S200 T1", "M104 S0 T1"):
            with self.subTest(command=command):
                self.assertRejected(sliced(command + "\n" + MOVE), tools=1)

    def test_multi_tool_requires_selection_before_extrusion(self):
        self.assertRejected(sliced())
        self.assertRejected(sliced("M83\nG1 E5\nT0\nG1 X1 E1\n"))
        self.assertEqual(self.inspect(sliced("T0\n" + MOVE))["tools"], [0])

    def test_compact_lowercase_numbered_lines(self):
        body = "n1m83*1\nn2t2*2\nN3 m104s200t2*3\nn4g1x1y1e.4*4\n"
        self.assertEqual(self.inspect(sliced(body))["tools"], [2])
        for bad in (
            "n5t7*5",
            "n5m104s200t7*5",
            "n5m620s1a*5",
            "t 9",
            "t-1",
            "T1.5",
            "T",
            "T=1",
            "T1000",
        ):
            with self.subTest(bad=bad):
                self.assertRejected(sliced("T0\n" + MOVE + bad + "\n"))

    def test_bambu_commands(self):
        for command in (
            "M620 S0A",
            "M621 S0A",
            "m620.1 E F523",
            "M1002 gcode_claim_action : 0",
            "M975 S1",
            "M639 AwAAAAAAAAA=",
            "G380 S2 Z30",
            "G392 S0",
            "G29.1 Z0",
            "T255",
        ):
            with self.subTest(command=command):
                self.assertRejected(sliced("T0\n" + MOVE + command + "\n"))

    def test_comments_are_not_commands(self):
        self.inspect(sliced("T0 ; T9\n" + MOVE + "; M620 S0A\n"))

    def test_heaters_for_unused_tools(self):
        base = "T0\n" + MOVE
        for bad in (
            "M104 S200 T2",
            "M109 R200 T2",
            "SET_HEATER_TEMPERATURE HEATER=extruder2 TARGET=200",
            "SET_HEATER_TEMPERATURE HEATER=extruder9 TARGET=0",
            "SET_PRESSURE_ADVANCE EXTRUDER=extruder4 ADVANCE=0.02",
            "ACTIVATE_EXTRUDER EXTRUDER=extruder1",
            "M104 T S200",
        ):
            with self.subTest(bad=bad):
                self.assertRejected(sliced(base + bad + "\n"))
        for good in (
            "M104 S0 T2",
            "SET_HEATER_TEMPERATURE HEATER=extruder2 TARGET=0",
            "PRINT_START EXTRUDER=220 BED=60",
            "M204 S500 T5000",
        ):
            with self.subTest(good=good):
                self.inspect(sliced(base + good + "\n"))

    def inspect_ifs(self, data):
        return inspect_gcode(data, preset=PRESET, tools=4, heaters=1)

    def test_ifs_feeders_share_heater_zero(self):
        body = (
            "M83\n"
            "M104 S220\n"
            "M109 S220 T0\n"
            "T1\n"
            "M104 S215\n"
            "SET_HEATER_TEMPERATURE HEATER=extruder TARGET=220\n"
            "G1 X1 Y1 E1\n"
            "M104 S0 T0\n"
        )
        self.assertEqual(self.inspect_ifs(sliced(body, used="2"))["tools"], [1])

    def test_ifs_rejects_other_heaters(self):
        for bad in (
            "M104 S200 T1",
            "M104 S0 T1",
            "M109 S200 T3",
            "SET_HEATER_TEMPERATURE HEATER=extruder1 TARGET=0",
            "TEMPERATURE_WAIT SENSOR=extruder1 MINIMUM=200",
            "SET_PRESSURE_ADVANCE EXTRUDER=extruder1 ADVANCE=0.02",
            "T4",
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.inspect_ifs(sliced("T1\n" + MOVE + bad + "\n"))

    def test_ifs_still_requires_feeder_selection(self):
        with self.assertRaises(ValueError):
            self.inspect_ifs(sliced())

    def test_heads_do_not_share_heater_zero(self):
        data = sliced("M104 S220 T0\nT1\n" + MOVE)
        for heaters in (None, 4):
            with self.subTest(heaters=heaters), self.assertRaises(ValueError):
                inspect_gcode(data, preset=PRESET, tools=4, heaters=heaters)

    def test_bad_heater_count(self):
        for heaters in (0, 2, 5, True, 1.0):
            with self.subTest(heaters=heaters), self.assertRaises(ValueError):
                inspect_gcode(
                    sliced("T0\n" + MOVE), preset=PRESET, tools=4, heaters=heaters
                )

    def test_heater_arguments(self):
        base = "T0\n" + MOVE
        setting = "SET_HEATER_TEMPERATURE "
        for bad in (
            "M104 S200 S200",
            "M104 T0 T0 S200",
            "M104 R200",
            "M109 S200 R200",
            "M104 200",
            "M104 S200 210",
            "M104 S",
            "M104 S=200",
            "M104 S-1",
            "M140 S60 S70",
            "M190 S-5",
            "M104.1 S200",
            "M0104 S200",
            "T00",
            setting + "TARGET=200",
            setting + "HEATER=extruder HEATER=extruder TARGET=0",
            setting + "HEATER=extruder TARGET=0 TARGET=200",
            setting + "HEATER=extruder TARGET=abc",
            setting + "HEATER=extruder TARGET=",
            setting + "HEATER=heater_bed TARGET=-1",
            setting + "HEATER = extruder",
        ):
            with self.subTest(bad=bad):
                self.assertRejected(sliced(base + bad + "\n"))
        for good in (
            "M104 S0",
            "M104 S 200",
            "M109 R200",
            "M140 S60",
            "M190 S60",
            setting + "HEATER=extruder",
            setting + "HEATER=heater_bed TARGET=60",
        ):
            with self.subTest(good=good):
                self.inspect(sliced(base + good + "\n"))

    def test_missing_metadata(self):
        for key in (
            "printer_settings_id",
            "gcode_flavor",
            "filament_colour",
            "filament_type",
            "version",
        ):
            with self.subTest(key=key):
                self.assertRejected(sliced("T0\n" + MOVE, **{key: None}))

    def test_wrong_metadata(self):
        cases = (
            {"printer_settings_id": PRESET.lower()},
            {"printer_settings_id": PRESET + " copy"},
            {"gcode_flavor": "marlin"},
            {"filament_type": "PLA;PLA"},
            {"filament_colour": "red;#00FF00;#0000FF;#00FFFF"},
        )
        for case in cases:
            with self.subTest(case=case):
                self.assertRejected(sliced("T0\n" + MOVE, **case))

    def test_conflicting_and_repeated_metadata(self):
        base = "T0\n" + MOVE
        self.inspect(sliced(base + "; gcode_flavor = klipper\n"))
        for line in (
            "; gcode_flavor = marlin",
            "; printer_settings_id = Other",
            "; filament_type = ABS;ABS;ABS;ABS",
            "; BambuStudio 01.00.00.00",
        ):
            with self.subTest(line=line):
                self.assertRejected(sliced(base + line + "\n"))

    def test_used_filament_header_must_agree(self):
        for used in ("2", "1,2,4", "0,2", "x"):
            with self.subTest(used=used):
                self.assertRejected(sliced(SPARSE, used=used))

    def test_used_tool_needs_filament_metadata(self):
        self.assertRejected(
            sliced("T3\n" + MOVE, filament_type="PLA", filament_colour="#FF0000")
        )

    def test_real_printing_move_required(self):
        for body in (
            "T0\n",
            "T0\nG1 X1 Y1\n",
            "T0\nM83\nG1 E5\n",
            "T0\nM83\nG1 X1 E-1\n",
            "T0\nM82\nG92 E5\nG1 X1 E4\n",
        ):
            with self.subTest(body=body):
                self.assertRejected(sliced(body))
        self.inspect(sliced("T0\nM82\nG92 E5\nG92 E0\nG1 X1 E1\n"))
        self.inspect(sliced("T0\nM83\nG3 I2 J0 E1\n"))

    def test_non_text_input(self):
        for data in (
            b"",
            b"PK\x03\x04",
            sliced() + b"\x00",
            sliced() + b"\xff\n",
            sliced() + b"G1 X1\rT3\n",
            sliced() + b"<html>\n",
        ):
            with self.subTest(data=data[-12:]):
                self.assertRejected(data, tools=1)

    def test_crlf(self):
        self.inspect(sliced().replace(b"\n", b"\r\n"), tools=1)

    def test_bad_arguments(self):
        for tools in (0, -1, True, 1.0, 17):
            with self.subTest(tools=tools):
                self.assertRejected(sliced(), tools=tools)
        with self.assertRaises(ValueError):
            inspect_gcode(sliced(), preset="", tools=1)

    def test_errors_do_not_echo_input(self):
        for data in (
            sliced("SECRET<>\n"),
            sliced("G1 XSECRET\n"),
            sliced("T0 SECRET\n"),
            sliced(printer_settings_id="SECRET"),
            sliced() + b"SECRET\xff\n",
        ):
            with self.assertRaises(ValueError) as caught:
                self.inspect(data, tools=1)
            self.assertNotIn("SECRET", str(caught.exception))
            self.assertIsNone(caught.exception.__cause__)


if __name__ == "__main__":
    unittest.main()
