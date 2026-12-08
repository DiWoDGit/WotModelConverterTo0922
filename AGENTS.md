# AGENTS.md

## Project purpose

This project converts World of Tanks vehicle XML data from the **new format to the old/legacy format**. The conversion direction is fixed: new → legacy. Do not implement the reverse direction unless the user explicitly changes the requirement.

Work only with XML data related to vehicles and their vehicle lists. XML files placed directly in the archive/project root are demonstration or test files; do not use them as the source of truth for matching the old and new vehicle schemas.

## Source data and matching rules

- Derive compatibility from the old and new XML data supplied with the current game data. Inspect the actual vehicle records, list definitions, element names, attributes, and values.
- Re-read the current source XML data on each run. Game updates can change the vehicle set and schema.
- Do **not** create or depend on a pre-generated vehicle table, per-vehicle mapping file, CSV, static inventory, or hardcoded vehicle IDs/names. Do not add special cases for individual vehicles.
- Use general transformation rules and infer vehicle-specific legacy values from the corresponding old-format XML/list context available at runtime.
- Never guess a legacy equivalent. If the matching old-format record does not provide enough evidence to determine a value, remove the unsupported value and record why.

## XML conversion policy

For every vehicle XML being converted, check both:

1. XML structure: elements and attributes must have an equivalent in the legacy format.
2. XML semantics: values must also be valid legacy values. Merely finding an element with the same name is not proof of compatibility.

Apply these rules:

- Preserve elements, attributes, and values that are supported by the legacy format.
- When a new-format element, attribute, or value has a clear semantic legacy equivalent, replace it with that equivalent.
- When no legacy equivalent exists, remove it from the converted XML and include it in the conversion report. Removing an unsupported feature must not abort conversion of the remaining vehicle data.
- Do not silently pass through unknown elements or values, and do not invent replacements.
- Keep the source XML files unchanged. Write converted files to the configured output location.

### Vehicle `<tags>` values

Treat values inside `<tags>` as semantic data and validate them against the old-format vehicle context. Do not limit validation to checking whether the XML element itself exists.

Examples of required rule behavior from the analysed data:

- Convert `aimingStabilizer_class*` values to the corresponding legacy `aimingStabilizer_Mk*` value.
- Convert `tankRammer_class*` to the concrete legacy rammer type only when the corresponding old vehicle data makes that type unambiguous. Otherwise remove the marker and report it.
- Resolve ventilation and spall-liner variants from the corresponding old-format vehicle record; do not guess a variant.
- Correct vehicle-class tag mismatches (for example, `heavyTank` versus `mediumTank`) only when the old-format record confirms the legacy value.
- Check every other tag value against the legacy context. Replace it when a supported equivalent is established; otherwise remove it and report it.

The previous analysis found new mechanics such as `physicalTracks`, `trackDebris`, `projectionDecal`, `supplySlots`, and `postProgressionTree` without equivalents in the analysed legacy data. Treat these as examples, not as a permanent hardcoded denylist: re-check the current source data and remove a feature only when the current legacy format has no equivalent.

## Vehicle list output

- Write converted list-entry XML files to `output/lists/`.
- Use one file per vehicle, named from the **vehicle entry name/identifier** (for example, `R155_Object_277.xml` or `J01_NC27.xml`).
- Do not use the nested numeric `<id>` value as the filename. That numeric value is an internal field and is not the unique vehicle filename identifier.
- Do not recreate nation subdirectories under `output/lists`.
- Keep list-entry files separate from the vehicle description XML files. Do not write list-entry output back to the original source paths.
- Check that entry-name filenames are unique in the current data before writing; report collisions rather than silently overwriting files.

## Missing source records and reporting

- If a new-format vehicle has no corresponding old-format source record, skip that vehicle rather than guessing or declaring it compatible.
- Record skipped vehicles and the reason.
- Produce a conversion report that records removed elements/attributes/tag values, their source vehicle/file, and the reason (no legacy equivalent, ambiguous mapping, or missing old source). Record replacements where useful for auditing.
- Unsupported features must be reported, but their presence must not stop conversion of otherwise convertible vehicles.
- Historical counts from previous data sets (including the earlier 32 missing old-format records) are not constants. Recalculate all counts from the current input data.

## Code organization

Keep the conversion logic separated into reusable modules:

- `vehicle_tag_transform.py`: tag-value conversion rules; expose `transform_tag_values()`.
- `vehicle_xml_transform.py`: vehicle XML structural and semantic conversion; expose `transform_vehicle_xml()`.
- `convert_new_vehicles_to_legacy.py`: command-line/orchestration entry point that discovers current inputs, runs conversion, writes outputs, and produces the report.

Keep these public function names stable unless a change is necessary and all call sites/tests are updated. Keep per-vehicle discovery and source-data inspection dynamic; do not move discovered vehicle mappings into static code or generated lookup files.

## Testing and validation

- Add or update unit tests for tag transformations and XML transformations.
- Cover confirmed replacements, unsupported-value removal, ambiguous values, missing old-format source records, list filename selection, and duplicate entry names.
- Test both XML structure and tag semantics. A test that checks only element names is insufficient.
- Validate generated XML against the legacy structure and values evidenced by the current old-format source data.
- Unsupported tags/features should be removed and reported without causing a conversion-wide failure.
- Keep test fixtures minimal and synthetic where possible. Do not package generated vehicle XML or full conversion outputs as test deliverables.
- Do not claim 100% compatibility with the actual game client based only on XML comparison. State clearly that client-level compatibility requires testing in the legacy game client.

## Deliverables and scope discipline

When preparing a distributable ZIP at the user's request, include **only Python source scripts/modules and tests**. Do not include generated XML, converted vehicle data, output folders, reports, CSV/tag-mapping tables, README files, or other conversion results in that ZIP.

Do not add a README or unrelated documentation unless the user explicitly asks for it. Keep changes focused on the conversion requirements above, avoid unrelated refactors, and do not introduce dependencies or project-wide behavior changes without a concrete need.

## Collision conversion reference fixtures

The repository includes collision/model reference data for debugging and regression tests:

- `xml_demo/new/` and `xml_demo/old/` contain XML-side examples for the new and legacy resource layouts.
- `model_examples/new.7z` and `model_examples/old.7z` contain corresponding model examples.

Treat these directories and archives as test/reference fixtures only. Production converter code must derive collision resources from the selected new-format input and must not read, copy, inspect, or branch on the legacy/old-format examples or the old converter implementation. Tests may compare generated output with the examples, including directory/tree shape and resource relationships, to detect structural regressions. Keep such comparisons in tests; do not make runtime conversion behavior depend on the old examples.

