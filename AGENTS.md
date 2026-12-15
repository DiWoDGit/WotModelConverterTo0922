# AGENTS.md

## Project purpose

This project converts World of Tanks vehicle XML data from the **new format to the old/legacy format**. The conversion direction is fixed: new → legacy. Do not implement the reverse direction unless the user explicitly changes the requirement.

Work only with XML data related to vehicles and their vehicle lists. XML files placed directly in the archive/project root are demonstration or test files; do not use them as the source of truth for matching the old and new vehicle schemas.

## Source data and compatibility rules

- The only source of vehicle, module, list, localization, texture and model values during conversion and packaging is `Output/Extracted`.
- The extraction stage may read the configured **new** RU/EU client packages, but it must materialize the selected source data into `Extracted` before conversion starts.
- Conversion, reconversion and packaging must not read the new client's package archives directly after extraction. Missing data must be reported from `Extracted`; do not recover it from an installed client.
- The old 0.9.22 client is a compatibility reference only. Use its knowledge through the embedded legacy schema: supported element paths, attributes, enum vocabularies, required structure and generic compatibility defaults.
- Never copy old-client vehicle records, module records, list entries, assets, translations or per-vehicle values into converted output. Never use a same-name or same-slot stock record to fill missing fields.
- The configured old-client directory is an installation destination for `res_mods/0.9.22.0.1`, not a conversion input. Its `res/packages` directory must never be scanned by conversion or packaging.
- Do not create or depend on a pre-generated vehicle table, per-vehicle mapping file, CSV, static inventory or hardcoded vehicle IDs/names. Vehicle discovery and extraction selection remain dynamic.
- Never guess a per-vehicle value. If the matching value is absent from `Extracted`, omit it where the legacy format permits, or report the affected vehicle/resource as incomplete.

## Absolute prohibition: installed legacy client is never a data source

- Never read, scan, open, parse, extract, hash, compare or copy data from the installed 0.9.22/legacy client. This is a hard prohibition, not a preference.
- This includes every file under the legacy client's `res/packages` (especially `scripts.pkg`), `res/scripts`, `res/gui`, vehicle catalogs, customization catalogs, vehicle lists, module catalogs, localization, textures and models.
- `config.LEGACY_CLIENT_PATH` is an installation destination only. Its `res_mods/0.9.22.0.1` directory may be written by packaging; its `res` directory must never be used as an input or traversed to recover missing data.
- Never fill gaps by copying a stock XML/catalogue/list/vehicle/module/resource from the installed legacy client. Missing source data must be reported, not recovered from that client.
- The configured new RU/EU source clients may be read only during extraction. Any shared source catalogues needed later (including `vehicles/<nation>/customization.xml`, `vehicles/common/customization.xml` and `vehicles/common/player_emblems.xml`) must first be materialized under `Output/Extracted/_catalogues`. Conversion and packaging must consume those files only from `Output/Extracted`; they must never reopen new-client package archives.
- The embedded legacy schema is the only allowed source of legacy compatibility knowledge. It contains generic structure and vocabulary, not installed-client vehicle records.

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

- If a required new-format vehicle, module, list entry or resource is absent from Extracted, skip only the affected conversion unit where safe and record the reason. No matching old-client vehicle or module record is required.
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
- Validate generated XML against the embedded legacy compatibility schema and generic legacy enum/default knowledge. Do not copy per-vehicle values from old-client packages.
- Unsupported tags/features should be removed and reported without causing a conversion-wide failure.
- Keep test fixtures minimal and synthetic where possible. Do not package generated vehicle XML or full conversion outputs as test deliverables.
- Do not claim 100% compatibility with the actual game client based only on XML comparison. State clearly that client-level compatibility requires testing in the legacy game client.

## Deliverables and scope discipline

When preparing a distributable ZIP at the user's request, include **only Python source scripts/modules and tests**. Do not include generated XML, converted vehicle data, output folders, reports, CSV/tag-mapping tables, README files, or other conversion results in that ZIP.

Do not add a README or unrelated documentation unless the user explicitly asks for it. Keep changes focused on the conversion requirements above, avoid unrelated refactors, and do not introduce dependencies or project-wide behavior changes without a concrete need.

## Collision conversion reference fixtures

Collision resources must be generated only from the selected vehicle's own new-format Havok/model inputs. Never borrow or substitute a collision model, geometry, material table, or resource link from a stock vehicle or another vehicle. Do not compare a converted vehicle's collision geometry with another vehicle or with a stock collision archive.

Validate collision output structurally instead: each configured `collisionModelClient` path must resolve, the BigWorld model must point to its own visual, the visual must resolve its primitive sections, and the primitive file must contain valid indexed geometry, material references, and a decomposable BSP2 tree. A missing source collision is an error to report, not a reason to synthesize geometry from another vehicle.

