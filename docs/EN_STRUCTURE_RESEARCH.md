# EN-02: offline structure compatibility audit

This report is deliberately distinct from a runtime data profile. It does not
activate the collector, connect to Android, invoke a device reader, or replace
any CN defaults. Static extraction alone does not establish semantic or live
compatibility.

## Reproduce

From repository root, using the original EN base and ARM64 split APK files:

    python -m unittest tools.game_update.test_region_compatibility -v
    python -m tools.game_update.region_compatibility BASE_APK ARM64_APK OUTPUT_JSON

Choose a separate ignored research output, not game_data or offsets. The tool
only accepts plain v29 metadata, extracts the two exact APK members into a
temporary directory, runs the existing file-only extractor, and compares
coverage with the bundled Android profile. It records SHA-256 fingerprints of
both APKs, both extracted inputs and the baseline profile. The report never
contains a ready-to-load offset bundle and always marks runtime_compatible false.

## Evidence distinctions

- apk_extracted: mapped field extracted from this APK.
- derived_size: upstream read-size estimate, not a declared field.
- missing_expected: expected mapped field absent from the extraction.
- baseline_only: existing CN definition without matching EN extraction evidence.
- source_helper_unverified: code-defined convenience constant, not an extracted field.
- unclassified: direct reference without a recognized evidence category.

The direct-reference scan counts distinct gs.Group.FIELD references within the
three reader packages. It is not a full call graph or a capability certification;
dynamic names, aliases, runtime dictionaries, container semantics and indirect
dependencies require separate validation. All capability claims remain static.

## Local result: Global 37.7.41

Compared to the current CN 2.8.01 profile, 39 of 41 mapped groups were found,
34 complete. 293 of 306 mapping entries extracted (one source-field alias).
Of those 293 entries, 163 matched the baseline and 130 differed. 55 of 94 CN
groups were not produced by the EN extraction. Six scheduler iterator static
checks passed. The existing required-field gate still fails five requirements.

The older Character member names m_blockedEnemyMgr and m_blockRadiusMgr are
present. This is evidence of a different ownership model, not proof that the
old reader or an alias would be correct. Enemy route-end and newer abnormal
resistance/buff fields also differ. AttributeType values match for all 39 names;
the other three extracted enums differ. No fallback values were adopted.

Direct reference coverage (extracted / derived / baseline-only / missing /
source helper): stage-global 15/1/11/0/0 (27 total), enemy 206/13/134/2/2
(357 total), character 63/4/96/4/2 (169 total). Counts overlap across packages
and are not a percentage of working runtime features.

Prioritize source-neutral offline observation contract tests next. Do not
interpret a successful audit command as a passing runtime compatibility gate.
