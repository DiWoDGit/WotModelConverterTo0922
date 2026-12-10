# SPECIAL vehicle converter

Standalone converter for the event vehicles stored in this directory. It converts the older 0.9.00/0.9.50 resources and vehicle configurations for World of Tanks 0.9.22.0.1. It does not import or modify the main converter scripts.

## Run the converter

From the repository root on the Windows machine with the 0.9.22 client installed:

\`\`\`powershell
py -3.11 SPECIAL\special_converter.py --dry-run
py -3.11 SPECIAL\special_converter.py
\`\`\`

To process only one extracted vehicle:

\`\`\`powershell
py -3.11 SPECIAL\special_converter.py --vehicle A00_T110E5
\`\`\`

The default client directory is \`C:\Tanki0922\Client\`. Override it with \`--client-dir\` when needed.

## Source folders

The converter reads top-level \`.pkg\` archives from these folders, with 0.9.50 taking priority over 0.9.00:

1. \`C:\Tanki0922\Client\res\packages0950\`
2. \`C:\Tanki0922\Client\res\packages0900\`

For localization it reads every \`.mo\` recursively from:

1. \`C:\Tanki0922\Client\res\lc_messages0950\`
2. \`C:\Tanki0922\Client\res\lc_messages0900\`

The newer snapshot wins for duplicate resource paths and message IDs; the older snapshot fills missing entries. The latest source MO header is retained, including plural-form rules.

## Output layout

Each vehicle is stored separately under:

\`\`\`
SPECIAL\res_mods\_special_data\<vehicle-id>\
    bundle.json
    list_entry.xml
    components\
        chassis.xml
        engines.xml
        guns.xml
        ...
    files\
        vehicles\<nation>\<vehicle-id>\...
        scripts\item_defs\vehicles\<nation>\<vehicle-id>.xml
        gui\maps\icons\vehicle\...
\`\`\`

The \`files\` directory contains only that vehicle's model resources, its vehicle XML and its icons. The \`components\` directory contains only modules referenced by that vehicle; shell definitions are included only when referenced by its selected guns. No stock client resource tree or other vehicle's files are copied into a vehicle bundle.

Shared localization is stored separately under \`SPECIAL\res_mods\_shared\0.9.22.0.1\`. Historical FMOD/Wwise source archives are stored separately under \`SPECIAL\res_mods\_special_sources\`; they are not part of any vehicle bundle and are not installed by the per-vehicle scripts.

## Enable and disable one vehicle

Both scripts require a vehicle ID. Run them once per vehicle:

\`\`\`powershell
py -3.11 SPECIAL\enable_special.py --vehicle A00_T110E5
py -3.11 SPECIAL\enable_special.py --vehicle G00_Karl

py -3.11 SPECIAL\disable_special.py --vehicle A00_T110E5
\`\`\`

Both scripts also accept \`--client-dir\` and \`--version\`.

Enabling a vehicle copies only the files listed in its own \`bundle.json\`, inserts only its own entry into the nation \`list.xml\`, and merges only its referenced modules into the shared component catalogues. Existing modules' target IDs are preserved; new modules receive unused IDs. Repeating the same enable operation is idempotent and does not create duplicate list/module entries.

The installer maintains a base copy of each common catalogue before the first SPECIAL change. After enabling or disabling a vehicle, it rebuilds the affected catalogue from that base plus the currently active vehicles. Disabling one vehicle therefore removes only that vehicle's list entry/modules and its own files; other active vehicles are reapplied and remain installed. Original client overrides are restored when the last SPECIAL vehicle using a catalogue is disabled. A file changed manually after activation is left untouched and reported as a conflict rather than overwritten.

The per-client activation state is stored in \`SPECIAL\res_mods\_special_state\<version>\`. Do not delete this state while any SPECIAL vehicle is active.

## Audio extraction and compatibility

The converter extracts the listed historical FMOD source containers from the old package sets into:

\`\`\`
SPECIAL\res_mods\_special_sources\audio\
\`\`\`

The configured source files are:

- 0.9.00: \`explosions_standard.fsb\`, \`friction.fsb\`, \`gui.fev\`, \`gui_button_arrows.fsb\`, \`gui_button_coins.fsb\`, \`gui_button_grey_button.fsb\`, \`explosions.fev\`, \`explosions_ammo.fsb\`.
- 0.9.50: \`ambient_birds_eagle.fsb\`, \`ambient_birds_forest_birds.fsb\`, \`ambient_birds_seagulls.fsb\`.

The raw containers are preserved. To split FSB files into individual sample files, place \`fsbext.exe\` beside \`special_converter.py\` or make \`fsbext\` available on PATH. The tool supports FSB1–FSB5. FEV files are event/metadata resources and are preserved as-is.

The converter also copies the target client's \`res\packages\audioww.pkg\audioww\` Wwise containers into:

\`\`\`
SPECIAL\res_mods\_special_sources\audio\0.9.22\audioww\
\`\`\`

To extract the embedded WEM media from those \`.bnk\` and \`.pck\` files, place \`bnkextr.exe\` beside \`special_converter.py\` or make \`bnkextr\` available on PATH. The converter runs it separately for each bank/package and records the extracted WEM count. Without this optional executable, the original BNK/PCK containers are still copied and inventoried. The command-line tool supports both \`.bnk\` and \`.pck\` inputs.

These historical FSB/FEV files are **source material only**. WoT switched from FMOD to Audiokinetic Wwise in 0.9.14, so old FSB/FEV banks cannot be loaded directly by the 0.9.22 Wwise engine.

**Unpacked loose sounds are not generally loaded by WoT.** The current sound-modding documentation describes MP3 overrides only for the two special events \`sixthSense\` and \`soundExploring\`; other sound events are stored in Wwise banks. Their media must be replaced inside the BNK/PCK structures, keeping bank metadata consistent, or rebuilt as a proper Wwise SoundBank and loaded with \`audio_mods.xml\`.

To create a playable 0.9.22 sound mod:

1. Use the WoT Wwise sound-mod project for the target client and Audiokinetic Wwise **2017.1.1**.
2. Extract/list old FSB samples with \`fsbext\`; extract the target BNK/PCK media with \`bnkextr\` to identify the matching Wwise event/media.
3. Import selected source sounds into the Wwise project as **Sound SFX**, or replace the matching WEM media inside its existing bank with a format-compatible asset.
4. Assign the sounds to the appropriate existing Wwise events (or create custom events and map the original events to them).
5. Generate a custom \`.bnk\` SoundBank with Events, Structures and Media included.
6. Put the generated bank and \`audio_mods.xml\` into \`res_mods\\<version>\\audioww\`; the XML must load the new bank and map each original event to the mod event.

The converter does not fabricate a BNK from FSB bytes: Wwise event/action structures and bank metadata must be built by Wwise. The target Wwise inventory and legacy audio extraction report are saved in \`special_converter_report.json\`.

## Reports and validation

The converter writes \`special_converter.log\` and \`special_converter_report.json\` in this directory. The report lists each vehicle's resources, isolated list/module bundle, icon and localization results, extracted legacy audio containers, and target Wwise bank inventory.

A successful unit-test run does not replace an in-client visual and audio loading test.
