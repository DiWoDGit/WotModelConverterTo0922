# SPECIAL vehicle converter

Standalone converter for the event vehicles stored in this directory. It converts the older 0.9.0/0.9.5 resources/configuration into the World of Tanks 0.9.22.0.1 override layout. It does not import or modify the main converter scripts and never writes to `res_mods`.

## Run

From the repository root on the Windows machine with the 0.9.22 client installed:

```powershell
py -3.11 SPECIAL\special_converter.py --dry-run
py -3.11 SPECIAL\special_converter.py
```

The default client directory is `C:\Tanki0922\Client`. Override it with `--client-dir` when needed.

## Hard-coded source folders

The converter reads top-level `.pkg` archives from these exact folders, in this priority order:

1. `C:\Tanki0922\Client\res\packages0950` (for example `vehicles_american.pkg`)
2. `C:\Tanki0922\Client\res\packages0900`

For localization it reads every `.mo` recursively from:

1. `C:\Tanki0922\Client\res\lc_messages0950`
2. `C:\Tanki0922\Client\res\lc_messages0900`

0.9.50 wins for duplicate resource paths and message IDs; 0.9.00 fills missing entries. The latest source MO header is retained, including its encoding and plural-form rules.

## Output

All game overrides are written under `res_mods2\0.9.22.0.1`:

- Vehicle model resources: `vehicles/<nation>/<vehicle-id>/...`
- Vehicle icons: `gui/maps/icons/vehicle/...` (interface, small and contour PNGs when present)
- Combined localization: `text/lc_messages/pixel.mo`
- Vehicle XML and required component catalogue updates: `scripts/item_defs/vehicles/...`

The converter infers resource roots from model links, validates BigWorld `.model` / `.visual` DataSections and `.primitives` files, preserves existing 0.9.22 component IDs, overlays old vehicle fields onto the 0.9.22 base XML, and merges list entries with collision-free IDs.

It records `special_converter.log` and `special_converter_report.json` in this directory. Missing source folders and missing vehicle icons are logged as warnings. Unreadable localization files are listed in the JSON report.

## Sound follow-up plan (not implemented yet)

Unique event engine, gun and explosion sounds are deliberately not copied in this pass. Before adding them:

1. Inventory audio resources in both historical package sets, including their package paths, formats, and references from vehicle XML/config and sound event definitions.
2. Compare the 0.9.00 and 0.9.50 versions, identify unique event files, and resolve dependencies such as banks, sound definitions, and shared effects.
3. Check what the 0.9.22 client can load. Convert only formats with a confirmed compatible path; do not blindly copy newer banks or event schemas.
4. Build a minimal isolated audio override in `res_mods2`, keep stock sounds as fallback, then validate engine start/idle/movement, firing, hit and explosion events in-client.
5. Add an audio inventory/report and automated file/reference checks before enabling sound installation by default.

A successful unit-test run does not replace an in-client visual/loading test.
