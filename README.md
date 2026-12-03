# Kuma schema refactor

Kuma reads the harvester SQLite schema (`observations`, `targets`, `seeds`, and `sources`) and provides a deterministic, auditable projection CLI. `PENDING` observations are deliberately not resolved; only explicitly `SCORED` rows are considered by `kuma project`. All emitted precursors remain internal-only with publication gates set to false. `kuma mock` generates downstream test fixtures without touching the database.

## Run

Requires Python 3.10+ and PyYAML.

```sh
python -m unittest discover -s tests -v
python -m kuma --data-root /path/to/data status --format json
python -m kuma --data-root /path/to/data project --limit 5 --format json
python -m kuma --data-root /path/to/data emit --out-dir /path/to/staging --dry-run --format json
python -m kuma --out-dir /tmp/kuma-fixtures mock --precursor-id sample-fixture --format json
```

Migration runs transactionally when `project` is invoked. It adds raw XYZ coordinates, backfills deterministic history-dependent outer pressure ordered by `(observed_at, obs_id)`, and creates `kuma_projections` referencing `observations(obs_id)`. `--force` only recomputes a projection for the current router version; it does not relax artifact publication gates. The `mock` subcommand is the supported path for synthetic downstream fixtures.

## Transitional notes

The repository's historical `precursor_bridge.py` uses obsolete `t_obs`/`t_tgt`/`t_seed` names and is not the canonical entry point after this refactor. The existing Stage 2/3 utilities are retained; Kuma-generated Stage 1 documents explicitly carry `_gates.allow_template_to_publish: false` and `publication_status: internal_only`.
