# Pure R/W CLI Contract (kuma)		
Plaintextkuma <subcommand> [OPTIONS]		
Subcommand	Purpose	Mutates
kuma status	Read-only inspection of PENDING observation counts by register (0–9) and axis (X, Y, Z).	None (pure read).
kuma project	Evaluates PENDING rows in harvester.db (register = 0), assigns 10-bucket Bagua register (1–8, or 9 for ineffable/fail), and updates taxonomy.db.	harvester.db, taxonomy.db
kuma emit	Materializes PROJECTED observations into 1_<hyphenated-precursor-id>.yml precursors in --out-dir and marks source rows EMITTED.	harvester.db, --out-dir/1_*.yml

## CLI Flags		
Flag	Type / Default	Behavior
--data-root	path (/home/kuro/data)	Locates harvester.db, taxonomy.db, and sidecars/ (kjv.yml, ds0p.yml, branding.yml).
--out-dir	path (/home/kuro/data/depot/staging)	Target directory for emit to write 1_<hyphenated-precursor-id>.yml artifacts.
--limit	int (5)	Maximum observations to process in one invocation (prevents runaway batching).
--register	int (1..8, optional)	Filters emit to a specific Bagua register (1=KUN through 8=QIAN); omitted = highest-pressure eligible bucket.
--axis	X | Y | Z (optional)	Restricts projection or emission to a single Sancai seed axis.
--precursor-id	str (optional)	Explicit hyphenated ID override (must match ^[a-z0-9]+(?:-[a-z0-9]+)*$; fails loudly on underscores).
--dry-run	flag (false)	Computes projections and renders manifest to stdout without writing YAML files or committing DB updates.
--format	yaml | json (default: yaml)	Output manifest format emitted to stdout (logs/diagnostics go strictly to stderr).

## Exit Codes		
0: Clean completion (including 0 rows matched—manifest reports count: 0).		
1: Runtime/projection failure.		
2: Invalid CLI flag or malformed --precursor-id.		
20: Missing DB or required sidecar (kjv.yml, ds0p.yml, branding.yml).		
22: SQLite lock timeout or schema mismatch.		

### Return Manifest Specification (stdout)
kuma writes only the structured manifest to stdout so lolth can parse it deterministically without scraping logs:

manifest_version: "1.0"
command: emit
dry_run: false
timestamp_utc: "2026-12-02T09:43:00Z"
db_state:
  pending_before: 408
  pending_after: 405
  projected_available: 12
artifacts:
  - precursor_id: "gothic-occult-witchcraft"
    filename: "1_gothic-occult-witchcraft.yml"
    path: "/home/kuro/data/depot/staging/1_gothic-occult-witchcraft.yml"
    sha256: "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    register: 8          # QIAN
    axis: "X"
    source_obs_ids: [104, 119, 287]
  - precursor_id: "zin"
    filename: "1_zin.yml"
    path: "/home/kuro/data/depot/staging/1_zin.yml"
    sha256: "8f434346648f6b96df89dda901c5176b10a6d83961dd3c1ac88b59b2dc327aa4"
    register: 6          # KAN
    axis: "Z"
    source_obs_ids: [312]
errors: []