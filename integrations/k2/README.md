# Creality K2 Plus

This adapter uses native F008 inventory over the LAN. No Z-Mod installation is needed on the K2 Plus. It reads the nozzle, bed and chamber temperatures and the material, product and RGB of each CFS bay. A single nozzle serves all bays. The external holder is excluded. Other K2 models need separate verification.

## Set up a local review

Run these commands from the repository root with Python 3.11 or newer.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install '.[k2]'
cp -n integrations/k2/example.toml local.toml
```

1. Edit [the local configuration](example.toml) copy. Replace the documentation address with the printer's private LAN IPv4 address. Set `boxes` to 1 or 2. Each product reported by CFS must map to a unique installed filament profile. Use separate entries for different grades, even within one polymer. Leave file transfer off.
2. Run `python integrations/k2/k2.py local.toml`. Open [Device](http://127.0.0.1:18184/) or your selected port. Compare temperatures and every bay against the printer. This local service assumes a trusted single-user computer. Any local process can view the status and act as Device. Never expose the service through a proxy.
3. Back up your slicer settings. Inspect [the four example user presets](presets/). These are experimental starting points for a 350 mm K2 Plus with a 0.4 mm nozzle. Verify plate type, temperatures, macros, offsets, line widths and material settings against your equipment. The example colors are illustrative. With Studio closed, copy the machine, process and two filament JSON files to the matching subfolders of your active Studio user profile, without overwriting any existing presets. You can substitute your own validated profiles by editing the configuration.
4. For the machine connection use OctoPrint, `http://127.0.0.1:18184` and the same URL with a trailing slash for Device. Keep the assigned port consistent. The terminal reports two local key **file paths**. Use the stock key for standard Studio and the patched key only for the [modified build](../README.md). Keep keys in your private user profile. Never share a paired preset or exported credentials.
5. Open a copy of an editable MakerWorld project and choose the K2 Plus machine and process. Check any inherited overrides. Use **Sync filaments from Z-Mod** in the modified build. Empty positions preserve numbering. Inputs 1–4 refer to 1A–1D and 5–8 to 2A–2D. Assign the object explicitly. In stock Studio, choose a single matching filament and color manually.
6. Slice one object using one material and inspect Preview. Choose **Print** in the modified build or **Upload** with no folder in stock Studio. Both lead to local review. A single-entry T0 project can match any exact bay. A multi-entry project with one used tool must also match that physical position. A match does not program the CFS. Verify it at the printer.

## Optional file storage

By default the review retains only a digest and material details. Set `allow_upload = true` and restart to retain a slice in memory for up to 30 minutes. Use this only with a trusted Moonraker installation on the same printer at port 7125. Disable any external auto-start watchers. If required, supply the name of an environment variable in `key_env`. The **Send file only** button requires one exact match, fresh inventory, an idle printer and a paused empty queue. The adapter sends a checksum and `print=false` and verifies the returned file metadata. On uncertainty inspect the file list before retrying. Discarding a review never deletes a file on the printer.

Storage has simulated coverage only. There is no CFS start command, multi-material printing or automatic bay remapping. Two-box inventory and single-material slice matching were checked on a K2 Plus. One-box inventory has simulated coverage. The complete graphical workflow and a physical print still need validation.

To uninstall, stop the process, restore your previous profiles and remove only the corresponding private key files. The optional macOS launchd mode requires the integrations directory on PYTHONPATH and a loopback socket named Bridge on the configured port.

## Sources

The [OrcaSlicer Creality host](https://github.com/OrcaSlicer/OrcaSlicer/blob/v2.5.4/src/slic3r/Utils/CrealityPrint.cpp) documents the native protocol in code. Example settings are adapted from [OrcaSlicer's Creality profiles](https://github.com/OrcaSlicer/OrcaSlicer/tree/v2.5.4/resources/profiles/Creality) for Bambu Studio, with changes to material selection, start and end commands, chamber handling and connection settings. Retain upstream credit and the [AGPL](../../LICENSE). See also the [Moonraker file API](https://moonraker.readthedocs.io/en/latest/external_api/file_manager/).
