# Z-Mod Studio

Use an editable MakerWorld model with a FlashForge or Creality printer from Bambu Studio. Choose your own machine, sync available materials in the modified build, re-slice the plate and review it in Device. This is an independent **experimental** integration. The software runs on your computer.

| Route | Inventory and Device | What happens after slicing |
| --- | --- | --- |
| [Stock Studio with the Z-Mod host](#connect-a-printer) | Local dashboard via Moonraker | Upload for review, then optional file storage |
| [Modified Studio with the Creator 5 Pro adapter](integrations/README.md) | Native filament sync and a local Device page | Print opens review. A separate opt-in confirmation can start the printer via the factory LAN API. |
| [Creality K2 Plus with CFS](integrations/k2/README.md) | Native Creality inventory, temperatures and modified Studio sync | Local single-material review and optional file storage. No remote start. |

[Build the modified slicer](BUILD.md) from pinned source to get the Prepare sync button. The stock app can use the local upload and review workflow. The K2 Plus uses its existing firmware. The FlashForge host requires Z-Mod. No account is needed for the local companion. Online Models and MakerWorld sign-in remain Studio features.

**Validation** covers simulated transfers and starts, live read-only inventory on a Creator 5 Pro and dual-CFS K2 Plus, and offline slice checks. A full graphical print has not been verified. Never send a pre-sliced Bambu plate to a different printer.

**Base host · upload only.** A successful Studio upload means the local inbox received the slice. The Device page is a separate review step. The base host has no command to start a print, move the machine, acknowledge a cleared bed or change a heater. Use trusted projects and inspect the preview. This is a consistency check, not a G-code sandbox.

## Try the simulated printer

Use Python 3.11 or newer. From an unpacked source release on macOS or Linux, run the following in a terminal. On Windows, use the executables under `.venv\\Scripts` instead of `.venv/bin`.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/zmod-studio serve examples/demo.toml
```

Open [Device on this computer](http://127.0.0.1:8180/). Pair using the contents of the private key file whose path the terminal displays. The key is local to this bridge. Keep it out of shared projects. The demo uses four simulated PLA inputs and cannot send a file to a printer. Stop the server with Control-C. The inbox holds one job in memory and clears on exit. Restarting requires pairing the browser again.

## Connect a printer

1. Copy [the example](examples/printer.toml) to `local.toml`. Set the Moonraker URL and exact name of your own verified Bambu Studio machine preset. Keep `allow_upload = false` during setup. Set `key_env` to the **name** of an environment variable if Moonraker requires an API key. Use a trusted local network. Never publish this service or Moonraker on the Internet.
2. Select the model and input count below. Run `zmod-studio probe local.toml` from the activated environment. Check the reported slots against the machine. This read-only probe checks Z-Mod macros and status. It cannot verify physical hardware or the printer's identity. Use one port and one configuration per printer.
3. Start `zmod-studio serve local.toml`. In the printer connection for a copy of the Studio preset, select OctoPrint. Use `127.0.0.1:8180` as the host and `http://127.0.0.1:8180/` for Device, adjusting both for your port. Use the bridge pairing key in Studio. Keep Moonraker credentials separate.
4. Open a **copy** of an editable 3MF. Select your actual machine, nozzle, plate, process and materials. Verify dimensions, negative parts, painted areas, startup, support and tool changes. Slice locally. A MakerWorld project may contain printer-specific code. Never forward a Bambu printer's sliced plate.
5. Choose **Upload** with no folder. The local receiver accepts one plain `.gcode` file, up to 128 MiB including multipart overhead. **Upload and Print** is rejected. Review the tools and reported inputs in Device. To inspect a file without a server, run `zmod-studio check local.toml file.gcode`.
6. To enable manual file transfer, change `allow_upload` to true and restart. Resubmit, then check the review box and confirm **Send file to printer**. Check the new filename in the printer file list. If a transfer is unconfirmed, look for that file before retrying. Clearing the inbox leaves printer files alone.

| Model | Configuration | Input policy |
| --- | --- | --- |
| Adventurer 5M and Pro | `ad5m` or `ad5m-pro` | One manual spool. Verify it yourself. |
| AD5X | `ad5x` with `inputs = 1` for manual feed or 4, 8, 12 or 16 for IFS | Feeders share one heater. IFS status must confirm the layout. |
| Creator 5 and Pro | `c5` or `c5-pro` | Four physical tool positions. T1 corresponds to head 2. |

Transfers normally require an idle printer. Optional `allow_storage_during_print = true` permits a new storage file during an active print only with a paused, empty Moonraker queue and ready Klipper. Upload is always requested with printing disabled and a checksum. Never use this option if an external watcher starts files automatically.

## Compatibility boundaries

- The open extension point is a Python driver in this companion. Studio's [compiled hosts](https://github.com/bambulab/BambuStudio/blob/v02.09.02.65/src/slic3r/Utils/PrintHost.cpp#L44-L57) include OctoPrint. The [Device web view](https://github.com/bambulab/BambuStudio/blob/v02.09.02.65/src/slic3r/GUI/Plater.cpp#L6180-L6205) can show this page. Stock Studio lacks this project’s Prepare sync button. Bambu Handy, camera streaming and automatic remapping are outside the base host.
- Supply your own validated slicing profiles. The bridge reads live `zmod_color` data when multiple inputs are configured. It preserves gaps and requires matching material and RGB. Database records alone do not prove a spool is present. A connection cannot validate pressure advance, geometry, bed adhesion, temperature limits or physical head pickup.
- Preflight expects Bambu Studio text headers, Klipper flavor, matching machine name, material and color arrays, and actual extrusion. Multi-input machines require explicit tool selection. Studio 2.9.2.65 can emit M639 on plates containing multiple objects. The bridge rejects this command. Inspect the original project and re-slice a single object separately if appropriate.
- The dashboard uses a local session. The API key authenticates Studio uploads. Keep installed drivers trusted. No driver sandbox is provided. To uninstall, stop the server, restore your earlier Studio preset, remove the local virtual environment and delete only the corresponding port key under `~/.zmod-studio/` if it is no longer needed.

## Extend and test

See [the driver contract](DRIVERS.md) and [license](LICENSE). Run `python -m unittest discover -s tests`. Tests use simulated status, uploads and G-code. The Creator 5 Pro has also been probed over a real read-only connection. Other models need on-device testing. Include synthetic fixtures and version details in reports. Exclude credentials, raw logs, private projects and IP addresses.

References include [Z-Mod supported models](https://wiki.zmod.link/), [Z-Mod's Orca agent](https://wiki.zmod.link/OrcaSlicer/), [Bambu Studio's OctoPrint implementation](https://github.com/bambulab/BambuStudio/blob/v02.09.02.65/src/slic3r/Utils/OctoPrint.cpp), [Moonraker file API](https://moonraker.readthedocs.io/en/latest/external_api/file_manager/) and the [Creator 5 bridge](https://github.com/jhicken/flashforge-bambu-bridge) as prior art.
