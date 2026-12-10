# English static reference research

The offline regional catalog is a research artifact, not a replacement for the
runtime game_data bundle. It never connects to a device or loads a collector.

Usage (repository root):

    python -m unittest tools.game_update.test_region_catalog -v
    python -m tools.game_update.region_catalog .cache/research-en-test/static-en-20261203 .cache/research-en-test/en-static-catalog-20261203.json

The input directory contains the seven public static tables recorded in
source_manifest.json and a phantom-levels directory with its own manifest.
Manifests must agree on repository, full commit and region; each listed input
is checked by byte count and SHA-256. The generator accepts historical enemy
Key/Value rows and the newer dictionary form. It preserves defined zeroes,
does not promote undefined attributes, and reports unresolved references.
Missing Phantom levels or exact enemy variants prevent output. The output is
explicitly static_reference_only and runtime_compatible=false. It must not be
installed as game_data. No live reader or offset profile is generated.

Validated research source: ArknightsAssets/ArknightsGamedata,
commit 355fef0592b6e2ff48eb8022a695e12fd91eaab1, region en,
resource VersionControl 52.10.0. Exact installed APK resource correspondence
has not been established. The original source tables and generated catalog
are retained in ignored research cache directories, not committed.
