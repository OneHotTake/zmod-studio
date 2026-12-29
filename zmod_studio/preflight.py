# SPDX-License-Identifier: AGPL-3.0-only
"""Offline preflight for plain Bambu Studio G-code aimed at Klipper/Z-Mod.

Pure text inspection: no file, network or printer access. Passing means the
file is consistent with the selected preset and tool count. It does not show
that the toolpaths, temperatures or macros are safe on a given machine.

Error messages are fixed text plus a line number, so that nothing from the
inspected file reaches logs or HTTP responses.
"""

import io
import re

__all__ = ["inspect_gcode"]

MAX_TOOLS = 16
MAX_FILAMENTS = 64

_META_KEYS = ("printer_settings_id", "gcode_flavor", "filament_colour", "filament_type")
_META = re.compile(r"; ({}) =(.*)".format("|".join(_META_KEYS)))
_USED = re.compile(r"; filament:(.*)")
_VERSION = re.compile(r"; BambuStudio (\d+(?:\.\d+){2,3})", re.ASCII)

_TRADITIONAL = re.compile(r"([GMT])[ \t]*(\d+)(\.\d+)?(?![\d._])[ \t]*(.*)", re.ASCII)
_EXTENDED = re.compile(r"([A-Z_][A-Z0-9_]*)(?:\s+(.*))?", re.ASCII)
_LINE_NUMBER = re.compile(r"N[ \t]*\d+[ \t]*", re.ASCII)
_CHECKSUM = re.compile(r"\*[ \t]*\d+$", re.ASCII)
_PARAM = re.compile(r"([A-Z])[ \t]*([^A-Z \t]*)")
_NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", re.ASCII)
_INDEX = re.compile(r"\d{1,6}", re.ASCII)
_HEATER = re.compile(r"EXTRUDER([1-9]\d?)?", re.ASCII)
_COLOUR = re.compile(r"#(?:[0-9A-Fa-f]{6}|[0-9A-Fa-f]{8})")
_MATERIAL = re.compile(r"[A-Za-z0-9][A-Za-z0-9 +_.\-]{0,31}")

_BAMBU_G = frozenset({39, 150, 380, 383, 392})
_HEAT_M = frozenset({104, 109, 140, 190})
_CHECKED_KEYS = frozenset(
    {"TOOL", "INITIAL_TOOL", "EXTRUDER", "HEATER", "SENSOR", "TARGET"}
)


def _fail(message, line=None):
    if line is not None:
        message = f"{message} (line {line})"
    raise ValueError(message) from None


def _is_bambu(letter, number, subcode):
    if letter == "M":
        return 620 <= number <= 640 or 960 <= number <= 1060 or number == 9833
    return number in _BAMBU_G or (number == 29 and subcode is not None)


def _params(text, wanted, line):
    found = {}
    for key, value in _PARAM.findall(text):
        if key in wanted:
            if key in found:
                _fail("duplicate command parameter", line)
            found[key] = value
    return found


def _number(value, line):
    if len(value) > 32 or not _NUMBER.fullmatch(value):
        _fail("malformed numeric parameter", line)
    return float(value)


def _index(value, tools, line):
    if not _INDEX.fullmatch(value) or int(value) >= tools:
        _fail("tool reference outside the printer's tool range", line)
    return int(value)


class _Scan:
    def __init__(self, tools, heaters):
        self.tools = tools
        self.heaters = heaters
        self.active = 0 if tools == 1 else None
        self.used = set()
        self.heated = set()
        self.meta = {}
        self.absolute_xyz = True
        self.absolute_e = True
        self.e = 0.0
        self.printed = False

    def set_meta(self, key, value, line):
        if self.meta.setdefault(key, value) != value:
            _fail("conflicting slicer metadata", line)

    def comment(self, text, line):
        match = _META.fullmatch(text)
        if match:
            self.set_meta(match.group(1), match.group(2).strip(), line)
            return
        match = _USED.fullmatch(text)
        if match:
            self.set_meta("filament", match.group(1).strip(), line)
            return
        match = _VERSION.fullmatch(text)
        if match:
            self.set_meta("version", match.group(1), line)

    def command(self, code, line):
        numbered = _LINE_NUMBER.match(code)
        if numbered:
            code = _CHECKSUM.sub("", code[numbered.end() :]).rstrip()
        match = _TRADITIONAL.fullmatch(code)
        if match:
            letter, digits, subcode, rest = match.groups()
            if len(digits) > 6:
                _fail("malformed command", line)
            number = int(digits)
            heating = letter == "M" and number in _HEAT_M
            # Klipper matches command names literally: T01 is not T1.
            if (letter == "T" or heating) and digits != str(number):
                _fail("malformed command", line)
            if heating and subcode:
                _fail("unsupported heater command", line)
            if letter == "T":
                if subcode or rest:
                    _fail("unsupported tool selection syntax", line)
                self.active = _index(digits, self.tools, line)
                self.used.add(self.active)
                return
            if letter == "M" and number in {
                23,
                24,
                28,
                29,
                30,
                32,
                112,
                500,
                502,
                997,
                999,
            }:
                _fail("unsupported system command", line)
            if _is_bambu(letter, number, subcode):
                _fail("Bambu-specific command", line)
            if subcode is None:
                self.standard(letter, number, rest, line)
            return
        match = _EXTENDED.fullmatch(code)
        if not match or match.group(1) in ("G", "M", "N", "T"):
            _fail("unrecognised G-code line", line)
        self.extended(match.group(1), match.group(2) or "", line)

    def standard(self, letter, number, rest, line):
        if letter == "G":
            if number <= 3:
                self.move(number, rest, line)
            elif number in (90, 91):
                self.absolute_xyz = number == 90
            elif number == 92:
                found = _params(rest, "XYZE", line)
                if "E" in found:
                    self.e = _number(found["E"], line)
                elif not found:
                    self.e = 0.0
        elif number in (82, 83):
            self.absolute_e = number == 82
        elif number in _HEAT_M:
            self.heat(number, rest, line)

    def heat(self, number, rest, line):
        if _PARAM.sub("", rest).strip():
            _fail("malformed heater command", line)
        found = _params(rest, "TSR", line)
        # R (wait for exact temperature) belongs to the waiting commands only.
        if "R" in found and (number in (104, 140) or "S" in found):
            _fail("ambiguous heater target", line)
        targets = [_number(found[key], line) for key in "SR" if key in found]
        if any(target < 0 for target in targets):
            _fail("negative heater target", line)
        if number in (140, 190):
            return
        # With one shared nozzle, the active feeder does not pick the heater.
        tool = self.active if self.heaters == self.tools else 0
        if "T" in found:
            tool = _index(found["T"], self.heaters, line)
        if tool is not None and any(target > 0 for target in targets):
            self.heated.add(tool)

    def move(self, number, rest, line):
        found = _params(rest, "XYEIJ", line)
        values = {key: _number(value, line) for key, value in found.items()}
        if "E" not in values:
            return
        if self.absolute_xyz and self.absolute_e:
            delta = values["E"] - self.e
            self.e = values["E"]
        else:
            delta = values["E"]
            self.e += delta
        if delta <= 0:
            return
        if self.active is None:
            _fail("extrusion before an explicit tool selection", line)
        planar = "XY" if number <= 1 else "XYIJ"
        if any(key in values for key in planar):
            self.used.add(self.active)
            self.printed = True

    def extended(self, name, rest, line):
        if name in {
            "SAVE_CONFIG",
            "RESTART",
            "FIRMWARE_RESTART",
            "FORCE_MOVE",
            "SET_KINEMATIC_POSITION",
            "SDCARD_PRINT_FILE",
            "ZSDCARD_PRINT_FILE",
            "UPDATE_DELAYED_GCODE",
            "RUN_SHELL_COMMAND",
        }:
            _fail("administrative command in print file", line)
        if name in ("ACTIVATE_EXTRUDER", "SYNC_EXTRUDER_MOTION"):
            _fail("unsupported extruder control command", line)
        setting = name == "SET_HEATER_TEMPERATURE"
        params = {}
        for token in rest.split():
            key, separator, value = token.partition("=")
            value = value.strip("\"'")
            if setting and not (key and separator and value):
                _fail("malformed heater command", line)
            if separator:
                if key in _CHECKED_KEYS and key in params:
                    _fail("duplicate command parameter", line)
                params[key] = value
        if setting:
            if "HEATER" not in params:
                _fail("malformed heater command", line)
            if "TARGET" in params and _number(params["TARGET"], line) < 0:
                _fail("negative heater target", line)
        for key in ("TOOL", "INITIAL_TOOL"):
            if key in params:
                _index(params[key], self.tools, line)
        for key in ("EXTRUDER", "HEATER", "SENSOR"):
            value = params.get(key, "")
            if not value.startswith("EXTRUDER"):
                continue
            match = _HEATER.fullmatch(value)
            if not match or int(match.group(1) or 0) >= self.heaters:
                _fail("heater reference outside the printer's heater range", line)
            if setting and "TARGET" in params and _number(params["TARGET"], line) > 0:
                self.heated.add(int(match.group(1) or 0))


def _split_list(value):
    items = [item.strip() for item in value.split(";")]
    return [
        item[1:-1] if len(item) >= 2 and item[0] == item[-1] == '"' else item
        for item in items
    ]


def _filaments(meta):
    colors = _split_list(meta["filament_colour"])
    materials = _split_list(meta["filament_type"])
    if len(colors) != len(materials) or len(colors) > MAX_FILAMENTS:
        _fail("inconsistent filament metadata")
    if not all(_COLOUR.fullmatch(color) for color in colors):
        _fail("invalid filament colour metadata")
    if not all(_MATERIAL.fullmatch(material) for material in materials):
        _fail("invalid filament type metadata")
    return materials, colors


def _declared_tools(value):
    declared = set()
    for item in value.split(","):
        item = item.strip()
        if not _INDEX.fullmatch(item) or int(item) < 1:
            _fail("invalid used-filament metadata")
        declared.add(int(item) - 1)
    return declared


def inspect_gcode(
    data: bytes, *, preset: str, tools: int, heaters: int | None = None
) -> dict:
    """Validate a sliced file and report the filaments it uses.

    ``preset`` must equal the file's printer_settings_id exactly; the caller
    decides which presets are allowed. ``tools`` is the number of tools or
    filament slots on the target printer. ``heaters`` defaults to ``tools``
    (one nozzle per tool); pass 1 when several feeders share one nozzle, as on
    IFS, where only heater 0 may be referenced. Returned ``tools`` are zero-based,
    and ``materials``/``colors`` are indexed by those original numbers.

    Raises ValueError on any rejection.
    """
    if not isinstance(data, bytes):
        _fail("G-code must be bytes")
    if not isinstance(preset, str) or not preset or preset != preset.strip():
        _fail("invalid preset argument")
    if type(tools) is not int or not 1 <= tools <= MAX_TOOLS:
        _fail("invalid tool count argument")
    if heaters is None:
        heaters = tools
    if type(heaters) is not int or heaters not in (1, tools):
        _fail("invalid heater count argument")
    if data.startswith(b"PK") or b"\x00" in data:
        _fail("not a plain-text G-code file")

    scan = _Scan(tools, heaters)
    # BytesIO splits on LF only, as Klipper's virtual SD card does.
    for line, raw in enumerate(io.BytesIO(data), 1):
        raw = raw.rstrip(b"\r\n")
        if b"\r" in raw:
            _fail("unsupported line ending", line)
        try:
            text = raw.decode("utf-8").strip()
        except UnicodeDecodeError:
            _fail("G-code is not valid UTF-8", line)
        if text.startswith(";"):
            scan.comment(text, line)
            continue
        code = text.partition(";")[0].rstrip()
        if code:
            # bytes.upper() changes ASCII only, unlike str.upper().
            scan.command(code.encode("utf-8").upper().decode("utf-8"), line)

    meta = scan.meta
    if "version" not in meta:
        _fail("missing Bambu Studio version header")
    if any(key not in meta for key in _META_KEYS):
        _fail("missing slicer metadata")
    if meta["printer_settings_id"] != preset:
        _fail("printer preset does not match")
    if meta["gcode_flavor"] != "klipper":
        _fail("G-code flavor is not klipper")
    materials, colors = _filaments(meta)
    if not scan.printed:
        _fail("no printing moves found")
    if max(scan.used) >= len(materials):
        _fail("used tool has no filament metadata")
    if heaters == tools and not scan.heated <= scan.used:
        _fail("heater targets a tool the print does not use")
    if "filament" in meta and _declared_tools(meta["filament"]) != scan.used:
        _fail("used tools disagree with slicer metadata")

    return {
        "tools": sorted(scan.used),
        "materials": materials,
        "colors": colors,
        "preset": preset,
    }
