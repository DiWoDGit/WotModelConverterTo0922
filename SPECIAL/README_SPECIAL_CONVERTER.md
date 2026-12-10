# SPECIAL vehicle converter

Standalone converter for the event vehicles stored in this directory. It converts the older SPECIAL resources/configuration into the World of Tanks 0.9.22.0.1 override layout. It does not import or modify the main converter scripts and never writes to `res_mods`.

## Run

From the repository root on the Windows machine with the 0.9.22 client installed:

```powershell
py -3.11 SPECIAL\special_converter.py --dry-run
py -3.11 SPECIAL\special_converter.py
```

The default client directory is `C:\Tanki0922\Client`. Override it with `--client-dir` when needed.

## Paths

- Historical resources are read from `res\packages0950` first, then `res\packages0900`.
- The matching historical XML/component data under `SPECIAL\vehicles0950` and `SPECIAL\vehicles0900` is used when available.
- Existing 0.9.22 base vehicle XML and component catalogues are read from `res\packages`.
- Converted overrides are written to `res_mods2\0.9.22.0.1`.

## Behaviour

- Vehicle resource roots are inferred from the tank's own model links (for example `vehicles/american/A00_T110E5`); the converter does not guess nation folder names from the directory ID.
- BigWorld `.model` / `.visual` DataSections and `.primitives` files are parsed and round-trip validated. Existing `.dds` assets are checked and preserved.
- Only component definitions referenced by each vehicle are merged into the matching 0.9.22 nation catalogues. Existing target IDs are preserved and collisions receive unused IDs.
- Vehicle XML is overlaid on the 0.9.22 base so target-only fields survive. The national `list.xml` entry is merged with a collision-free ID.
- Writes are atomic per file. The converter records `special_converter.log` and `special_converter_report.json` in this directory.

The report marks missing source/base data or unresolved component references as partial/errors. A successful unit test run does not replace an in-client visual/loading test.
