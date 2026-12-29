# Bambu Studio with Z-Mod sync

[Build from pinned source](../BUILD.md) · [Creality K2 Plus setup](k2/README.md) · [Base host](../README.md)


This is an independent AGPL integration. It has a native Studio patch and an optional Creator 5 adapter. The Studio patch is built against [Bambu Studio v02.09.02.65](https://github.com/bambulab/BambuStudio/tree/v02.09.02.65). The optional adapter extends [jhicken’s FlashForge Bambu Bridge](https://github.com/jhicken/flashforge-bambu-bridge/tree/b34d12e0fa9ceb01dba8d4894be02eebb5d56471). Keep their licenses and corresponding source with any distribution. The private vendor networking module is not part of this package.

## Daily use on a Creator 5

1. Open an editable project from Online Models. Select the plate you want. Choose your Creator 5 preset in Prepare. Check the nozzle, process, size, bed and supports. Keep the actual printer’s machine and material settings when discarding settings from a different machine.
2. Click **Sync filaments from Z-Mod** beside Project Filaments. Check the list and apply. Project number 2 means physical head 2. To use that head, select the object and press 2. Sync changes the filament definitions. Existing painting and assignments stay in place. Empty positions are never compressed. Reduce excess colors and resolve mixed filaments before sync.
3. Slice and review the preview. The patched **Print** action sends the slice to local review. With the Creator 5 adapter, Device shows the actual slots and a second confirmation. Changing heads requires a new slice. If the printer is clear, check **Build plate installed and clear** and press **Print**. In review mode the last button is disabled. Cancel removes the local job.
4. An uncertain network response after confirming a print requires checking the printer. Do not submit a second job to resolve a timeout. The host never automatically clears the printer screen or retries a start.

## Build and protocol

Apply `bambu-studio.patch` with `git apply` to the Studio tag above. Build with the vendor’s build tools for your platform. The patch uses a separate app data directory. Give the app a separate bundle identifier when installing alongside Studio. Keep the factory app and the new build independent.

For the Creator 5 and K2 adapters only, opt in your own trusted local machine preset. The base host requires ordinary Upload with the marker omitted. The patched Print button sends the OctoPrint print flag to request review, which a conventional server could treat as an immediate start. Set the beginning of printer_notes to `Z-Mod Studio v1`, host_type to `octoprint`, print_host to `http://127.0.0.1:8180` or another local port, print_host_webui to that URL with a trailing slash and printhost_apikey to the local bridge key. Keep secrets in owner-only files and out of projects. A host must implement review before start. Never point this profile at a stock OctoPrint server. Other printers retain their normal controls.

The authenticated GET endpoint `/zmod/v1/filaments` uses the same X-Api-Key header as Studio uploads. It returns version 1, the exact machine name and one ordered record for each physical slot. The driver maps reported material names to locally installed preset names using a TOML `[profiles]` table. Unmapped materials stop sync. A manually loaded single spool cannot announce its own identity. The base host offers inventory and storage only. Its review page has no start function.

## Creator 5 adapter

Install this package and check out the bridge at the pinned commit above. Apply `device.patch` to the bridge. Add the checkout to PYTHONPATH and run `python integrations/creator5.py local.toml`. Use a private configuration based on the following example. The adapter expects a paired Creator 5 Pro LAN preset owned by your account, with the printer and Moonraker on the same private address. The saved pairing stays in its original location. Orca need not run.

```toml
model = "c5-pro"
driver = "zmod"
port = 8180
url = "http://192.0.2.10:7125"
preset = "My Creator 5 Pro"
lan_preset = "/path/to/Creator 5 Pro 0.4 LAN.json"
allow_upload = false
allow_print = false
allow_controls = false
[profiles]
PLA = "Generic PLA @FF C5 Pro"
ASA = "Generic ASA @FF C5 Pro"
```

Only enable allow_print after checking the installed tool, machine macros, temperatures and template output. The adapter requires agreement between the slice, Z-Mod inventory and factory API. It transmits the original G-code with explicit slot mappings in one factory upload. It does not rewrite tool commands. Device controls and file storage are separate flags. The local server uses a per-user socket on macOS when passed `--launchd` and otherwise runs in the foreground. Use on a trusted workstation only.

Run `python -m unittest discover -s tests`. With the pinned bridge directory, tests and integrations on PYTHONPATH also run `python -m unittest test_creator5`. Those adapter tests use mock devices. They do not start a printer.
