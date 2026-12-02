Both findings are legitimate blockers before merging or running that migration on harvester.db:

    Missing Inner/Outer XYZ Source →→ Register 9 Collapse: Existing observations rows only carry seed_id (plus score, y_raw, y_dampened), and if the migration adds nullable inner/outer (X, Y, Z) columns without backfilling or deriving them from seeds.axis + observations, every historical observation hits the adapter's missing-coordinate check and collapses into Register 9 (INEFFABLE) instead of routing to Buckets 1–8 (KUN–QIAN).

    Non-Transactional .up.sql Migration: Without BEGIN IMMEDIATE; ... COMMIT; (plus a matching .down.sql or guarded pre-check), a mid-flight failure leaves harvester.db half-migrated while still reporting transactional application in the docs.

1. Canonical Derivation Rule for Inner & Outer (X, Y, Z)

Keep the derivation deterministic and single-source by computing coordinates from seeds.axis and observations (applying the 0.25x dampening on Y and excluding ID from routing):

    Inner (X, Y, Z) (Structural Posture): Derived from the observation's seed axis (seeds.axis) and normalized signal score (score clamped to [0.0, 1.0], or y_dampened when axis = 'Y'):

        axis = 'X' →→ (min(1.0, score), 0.0, 0.0)

        axis = 'Y' →→ (0.0, min(1.0, COALESCE(y_dampened, score * 0.25)), 0.0)

        axis = 'Z' →→ (0.0, 0.0, min(1.0, score))

    Outer (X, Y, Z) (Surface Heat / Velocity Pressure): Derived from normalized engagement/delta pressure on the same axis (defaulting to 0.0 for single-pass baseline observations where velocity delta is 0.0, so 0.0 is an explicit valid coordinate rather than NULL).

    Zero-Energy Handling: Only observations where score <= 0.0 (and COALESCE(y_dampened, 0.0) <= 0.0) legitimately project to (0.0, 0.0, 0.0) →→ Register 9 (INEFFABLE); active observations with positive score on X, Y, or Z route cleanly into ZHEN (5), KAN/KUN (3/1), or GEN (2).

2. Transactional .up.sql Migration + Backfill

Wrap the schema change and backfill inside a single transaction so either the entire migration commits cleanly or SQLite rolls back untouched:
SQL

PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 5000;

BEGIN IMMEDIATE;

-- 1. Add inner and outer XYZ coordinate columns (defaulting to 0.0 after backfill)
ALTER TABLE observations ADD COLUMN inner_x REAL;
ALTER TABLE observations ADD COLUMN inner_y REAL;
ALTER TABLE observations ADD COLUMN inner_z REAL;
ALTER TABLE observations ADD COLUMN outer_x REAL;
ALTER TABLE observations ADD COLUMN outer_y REAL;
ALTER TABLE observations ADD COLUMN outer_z REAL;

-- 2. Backfill existing observations deterministically from seeds.axis + score/y_dampened
UPDATE observations
SET
    inner_x = CASE
        WHEN (SELECT s.axis FROM seeds s WHERE s.seed_id = observations.seed_id) = 'X'
        THEN MIN(1.0, MAX(0.0, COALESCE(score, 0.0)))
        ELSE 0.0
    END,
    inner_y = CASE
        WHEN (SELECT s.axis FROM seeds s WHERE s.seed_id = observations.seed_id) = 'Y'
        THEN MIN(1.0, MAX(0.0, COALESCE(y_dampened, COALESCE(score, 0.0) * 0.25)))
        ELSE 0.0
    END,
    inner_z = CASE
        WHEN (SELECT s.axis FROM seeds s WHERE s.seed_id = observations.seed_id) = 'Z'
        THEN MIN(1.0, MAX(0.0, COALESCE(score, 0.0)))
        ELSE 0.0
    END,
    outer_x = 0.0,
    outer_y = 0.0,
    outer_z = 0.0;

-- 3. Index non-null routed observations for register queries
CREATE INDEX IF NOT EXISTS idx_obs_inner_xyz
    ON observations (inner_x, inner_y, inner_z);

COMMIT;

(Note: SQLite does not allow ALTER TABLE ... ALTER COLUMN SET NOT NULL directly without table rebuild, so the adapter should treat NULL inner coordinates as a hard schema/ingestion error—triggering a rollback or quarantine—while valid zeroed coordinates 0.0 pass through normally.)
3. Adapter Contract Updates (So New & Existing Rows Agree)

    On Write (harvester / sisyphus): Populate inner_x, inner_y, inner_z and outer_x, outer_y, outer_z explicitly at insert time using the same axis-projection function used in the backfill (0.0 for inactive axes, never NULL).

    On Read (kuma / adapter):

        Reject NULL in any of (inner_x, inner_y, inner_z) as an unmigrated/corrupt row (ValueError / quarantine) rather than silently aliasing NULL to 0.0 and dumping valid rows into Register 9.

Here is a compact Kuma Implementation Contract covering the remaining outer-heat math, schema/persistence fields, partial-migration guards, CLI semantics, and Stage 1 YAML emission rules.
1. Outer (X, Y, Z) Derivation & Persistence

    Axis & Score Rules: Let s_norm = clamp(score, 0.0, 1.0) and yd_norm = clamp(coalesce(y_dampened, y_raw * 0.25, score * 0.25), 0.0, 1.0).

    Historical Delta Pressure: For axis = 'X' or 'Z', let delta_pos = max(0.0, s_norm - prev_s_norm) (from the prior observation of the same target_id/seed_id, or 0.0 if none). For axis = 'Y', yd_norm already reflects 0.25x dampening, and delta_pos = max(0.0, yd_norm - prev_yd_norm) * 0.25.

    Outer Heat Formula:

        outer_x = clamp(0.6 * s_norm + 0.4 * delta_pos, 0.0, 1.0) when seeds.axis == 'X', else 0.0.

        outer_y = clamp(0.6 * yd_norm + 0.4 * delta_pos, 0.0, 1.0) when seeds.axis == 'Y', else 0.0.

        outer_z = clamp(0.6 * s_norm + 0.4 * delta_pos, 0.0, 1.0) when seeds.axis == 'Z', else 0.0.

    Persistence Policy: Outer XYZ is computed and persisted on every observation row at write/backfill time (never left NULL on valid rows, and never silently reset to zero on read without recording). Recompute only when explicitly running --recompute-outer or backfilling historical rows.

2. Column Naming & Persistence Fields

Use unprefixed inner_* / outer_* on observations (matching the migration) and explicit kuma_* columns on the projection/routing record so raw coordinates and Bagua classifications do not collide:

    On observations (raw/derived coordinates):

        inner_x, inner_y, inner_z (REAL, non-null after migration/backfill)

        outer_x, outer_y, outer_z (REAL, non-null after migration/backfill)

    On kuma_projections (keyed by observation_id):

        kuma_inner_x, kuma_inner_y, kuma_inner_z (REAL NOT NULL)

        kuma_outer_x, kuma_outer_y, kuma_outer_z (REAL NOT NULL)

        kuma_bucket (INTEGER NOT NULL, 1–9; 0 reserved/unrouted)

        kuma_inner_register, kuma_outer_register (TEXT NOT NULL, e.g., GEN, KUN, or INEFFABLE)

        kuma_yao_inner, kuma_yao_outer (TEXT NOT NULL, 3-bit tuples/strings like "0,0,1")

        kuma_hex_code (INTEGER NOT NULL), kuma_hex_ssot (TEXT NOT NULL, e.g., "0x01[o:KUN/i:GEN]")

        kuma_reason (TEXT NOT NULL), projected_at (TEXT NOT NULL, ISO-8601 UTC)

        emit_status (TEXT NOT NULL DEFAULT 'pending', one of 'pending' | 'emitted' | 'skipped' | 'failed'), emitted_at (TEXT), emitted_artifact (TEXT)

3. Partial-Migration Guards, Locking & Idempotency

    Partial-Migration Guard: Before running DDL, inspect PRAGMA table_info(observations). Add only missing columns (inner_x..outer_z), wrap the entire migration + backfill in BEGIN IMMEDIATE; ... COMMIT;, and fail fast if any row still has NULL in inner_x, inner_y, or inner_z after backfill.

    Write Locking: Acquire BEGIN IMMEDIATE with PRAGMA busy_timeout = 5000; and WAL mode enabled; abort with non-zero exit if locked past timeout rather than writing partial state.

    Rerun & Idempotency: Key kuma_projections on UNIQUE(observation_id, router_version). Rerunning project on already-projected rows is a no-op unless --force is passed. Rerunning emit skips rows already marked emit_status = 'emitted' whose output file exists unless --force is set.

4. CLI Commands, Manifests & Exit Codes

    kuma status: Read-only health/coverage check—reports DB path, pending vs. migrated/backfilled observations count, any NULL inner coordinate anomalies (exit 2 if found), counts per kuma_bucket (1–9), and pending vs. emitted counts.

    kuma project: Computes and persists kuma_projections for unprojected observations (and flags NULL inner coords as invalid rather than routing to Register 9). Writes a run manifest (project_manifest_<ts>.json) with counts (projected, skipped, errors, bucket_histogram).

    kuma emit: Generates Stage 1 YAMLs for eligible kuma_projections rows, marks those rows emit_status = 'emitted' (with emitted_at and emitted_artifact), and writes emit_manifest_<ts>.json listing emitted files, source_obs_ids, and any skipped/failed items.

    Exit Codes: 0 = clean completion (including zero work to do); 1 = runtime/IO/DB error; 2 = data/schema/coordinate validation failure.

5. Stage 1 YAML Grouping & source_obs_ids Rules

    Filename & ID Rule: Emit 1_<slug>.yml using hyphens only in <slug> (no underscores after 1_, e.g., 1_resolve-ai.yml), with quote_cue: {library: null, key: null} by default so unmapped motifs never fall into accidental quote tie-breaks.

    Grouping Rule: Group observations into one Stage 1 precursor YAML when they share the same (kuma_bucket, kuma_hex_ssot, seed_group_or_axis) within a single emit batch (or emit 1-to-1 when --per-obs is requested). Keep ID (#DarkerSideOfPassion, #DS0P, ledante.com) as an orthogonal metadata/attribution field—never part of the grouping key or XYZ routing.

    Provenance (source_obs_ids): Store the sorted, deduplicated list of contributing observation IDs under _analysis_meta.source_obs_ids (e.g., ["obs_101", "obs_102"]), alongside bucket, hex_ssot, and xyz_tuple in _bagua_projection, so every Stage 1 artifact traces cleanly back to exact DB rows.

Those six findings pinpoint every gap that would turn a doc-only contract into a buggy implementation if coded directly. Here is the exact closure for each of the six blockers so the migration, Kuma router, and CLI can be implemented unambiguously.
1. Coordinate Semantics & Eliminating Double Y-Dampening

    Raw vs. pre-dampened rule: observations.inner_x, observations.inner_y, observations.inner_z and observations.outer_x, observations.outer_y, observations.outer_z store raw/un-dampened [0.0, 1.0] axis intensities (0.0 for inactive axes, never NULL on valid rows).

    Single point of 0.25x Y dampening: y_dampen (0.25) is applied only once, inside Kuma's projection function (y_eff = clamp(y_val * y_dampen, 0.0, 1.0)). Never pass pre-dampened Y into project() with y_dampen=0.25 again, and never store y_dampened as inner_y if project() multiplies by 0.25.

    What y_dampen means at projection time: It is the projection multiplier (default 0.25) applied to raw Y (inner_y for inner posture, outer_y for outer heat) during Bagua classification. kuma_inner_y and kuma_outer_y in kuma_projections persist the effective (already-dampened) Y values used to compute the trigram/bucket.

2. Deterministic Previous-Observation & Outer-Heat Rule

    History scope & ordering: For any observation obs on seed_id, look only at prior observations sharing the same (target_id, seed_id) if obs.target_id IS NOT NULL, or the same seed_id with target_id IS NULL otherwise. Order strictly by:observed_at ASC, id ASC (taking the immediately preceding row with (observed_at, id) < (obs.observed_at, obs.id)).

    Source of previous normalized values: Compute previous normalized axis values deterministically from the prior observations row's stored columns (score, y_raw, y_dampened / inner_y)—never from mutable/re-run kuma_projections rows—so identical observations tables always yield identical outer heat regardless of projection order or reruns.

    Exact outer-heat math:

        Let curr_raw be clamp(score, 0.0, 1.0) for X/Z, and clamp(coalesce(y_raw, score, 0.0), 0.0, 1.0) for Y. Let prev_raw be the matching axis's prior raw value (0.0 if no prior row exists).

        delta_pos = max(0.0, curr_raw - prev_raw).

        For axis == 'Y', dampen both level and positive delta by 0.25 (y_dampen):outer_y = clamp((0.6 * curr_raw + 0.4 * delta_pos) * y_dampen, 0.0, 1.0) (and outer_x = 0.0, outer_z = 0.0).

        For axis == 'X': outer_x = clamp(0.6 * curr_raw + 0.4 * delta_pos, 0.0, 1.0) (outer_y = 0.0, outer_z = 0.0).

        For axis == 'Z': outer_z = clamp(0.6 * curr_raw + 0.4 * delta_pos, 0.0, 1.0) (outer_x = 0.0, outer_y = 0.0).

3. Canonical Column Names & kuma_projections DDL

Standardize on one set of names across SQL, Python models, and docs:

    Bucket: kuma_bucket (INTEGER NOT NULL, 1–9; 0 never emitted).

    Registers (always text trigram/state names): kuma_inner_register and kuma_outer_register (TEXT NOT NULL, e.g. 'KUN', 'GEN', 'KAN', 'XUN', 'ZHEN', 'LI', 'DUI', 'QIAN', or 'INEFFABLE').

    Hex: kuma_hex_code (INTEGER NOT NULL, 0–63) and kuma_hex_ssot (TEXT NOT NULL, e.g. '0x01[o:KUN/i:GEN]'). Use kuma_hex_ssot everywhere in code/manifests rather than alternating with kuma_hex_key.

SQL

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS kuma_projections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    observation_id INTEGER NOT NULL,
    router_version TEXT NOT NULL,
    kuma_inner_x REAL NOT NULL,
    kuma_inner_y REAL NOT NULL,
    kuma_inner_z REAL NOT NULL,
    kuma_outer_x REAL NOT NULL,
    kuma_outer_y REAL NOT NULL,
    kuma_outer_z REAL NOT NULL,
    kuma_bucket INTEGER NOT NULL CHECK (kuma_bucket BETWEEN 1 AND 9),
    kuma_inner_register TEXT NOT NULL,
    kuma_outer_register TEXT NOT NULL,
    kuma_yao_inner TEXT NOT NULL,
    kuma_yao_outer TEXT NOT NULL,
    kuma_hex_code INTEGER NOT NULL CHECK (kuma_hex_code BETWEEN 0 AND 63),
    kuma_hex_ssot TEXT NOT NULL,
    kuma_reason TEXT NOT NULL,
    projected_at TEXT NOT NULL,
    emit_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (emit_status IN ('pending', 'emitted', 'skipped', 'failed')),
    emitted_at TEXT,
    emitted_artifact TEXT,
    UNIQUE (observation_id, router_version),
    FOREIGN KEY (observation_id) REFERENCES observations(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_kuma_proj_obs_ver
    ON kuma_projections (observation_id, router_version);

CREATE INDEX IF NOT EXISTS idx_kuma_proj_emit_bucket
    ON kuma_projections (emit_status, kuma_bucket);

4. Guarded Migration & Rollback Wrapper

In Python (or SQLite script runner), check PRAGMA table_info(observations) before issuing ALTER TABLE, add only missing columns, wrap the entire migration + backfill + post-backfill check in BEGIN IMMEDIATE / COMMIT with ROLLBACK on any error:
Python

EXPECTED_OBS_COLS = {
    "inner_x": "REAL",
    "inner_y": "REAL",
    "inner_z": "REAL",
    "outer_x": "REAL",
    "outer_y": "REAL",
    "outer_z": "REAL",
}

def apply_observations_migration(conn) -> None:
    existing = {row[1] for row in conn.execute("PRAGMA table_info(observations)").fetchall()}
    conn.execute("PRAGMA busy_timeout = 5000;")
    conn.execute("BEGIN IMMEDIATE;")
    try:
        for col, col_type in EXPECTED_OBS_COLS.items():
            if col not in existing:
                conn.execute(f"ALTER TABLE observations ADD COLUMN {col} {col_type};")

        conn.execute("""
            UPDATE observations
            SET
                inner_x = CASE
                    WHEN (SELECT s.axis FROM seeds s WHERE s.seed_id = observations.seed_id) = 'X'
                    THEN MIN(1.0, MAX(0.0, COALESCE(score, 0.0)))
                    ELSE 0.0
                END,
                inner_y = CASE
                    WHEN (SELECT s.axis FROM seeds s WHERE s.seed_id = observations.seed_id) = 'Y'
                    THEN MIN(1.0, MAX(0.0, COALESCE(y_raw, score, 0.0)))
                    ELSE 0.0
                END,
                inner_z = CASE
                    WHEN (SELECT s.axis FROM seeds s WHERE s.seed_id = observations.seed_id) = 'Z'
                    THEN MIN(1.0, MAX(0.0, COALESCE(score, 0.0)))
                    ELSE 0.0
                END,
                outer_x = COALESCE(outer_x, 0.0),
                outer_y = COALESCE(outer_y, 0.0),
                outer_z = COALESCE(outer_z, 0.0)
            WHERE inner_x IS NULL OR inner_y IS NULL OR inner_z IS NULL
               OR outer_x IS NULL OR outer_y IS NULL OR outer_z IS NULL;
        """)

        null_count = conn.execute("""
            SELECT COUNT(*) FROM observations
            WHERE inner_x IS NULL OR inner_y IS NULL OR inner_z IS NULL;
        """).fetchone()[0]
        if null_count > 0:
            raise RuntimeError(f"Post-backfill validation failed: {null_count} NULL inner coords remain")

        conn.execute("CREATE INDEX IF NOT EXISTS idx_obs_inner_xyz ON observations (inner_x, inner_y, inner_z);")
        conn.execute("COMMIT;")
    except Exception:
        conn.execute("ROLLBACK;")
        raise

5. NULL / Quarantine Policy, CLI Semantics & Stage 1 Collisions

    Unambiguous NULL inner coordinate rule: NULL in inner_x, inner_y, or inner_z is always an invalid/unmigrated coordinate—it never projects to Register 9 (INEFFABLE). Register 9 is reserved strictly for valid 0.0 coordinates (inner_x == 0.0 AND inner_y == 0.0 AND inner_z == 0.0).

        In kuma status: reports null_coord_rows and exits with code 2 if > 0.

        In kuma project: skips/quarantines rows with any NULL inner coordinate (incrementing quarantined_null_coords in the manifest and never writing a Register-9 projection for them), and exits with code 2 if any invalid/quarantined rows are encountered (1 on DB/IO failure, 0 when clean).

    Collision-free Stage 1 filenames & grouping: Include a short deterministic hash of the group scope (seed_group / axis / source_obs_ids signature) in the slug when grouping, e.g.:1_<bucket>-<register>-<axis>-<short_hash>.yml (using hyphens only, never underscores after 1_). That way two separate batches or seed groups sharing (kuma_bucket, kuma_hex_ssot, axis) never overwrite each other's 1_<slug>.yml or emitted_artifact path.

    Exact JSON manifest schemas:

        project_manifest_<ts>.json:
        JSON

        {
          "command": "project",
          "router_version": "v1",
          "generated_at": "2026-12-02T15:06:00Z",
          "counts": {
            "evaluated": 0,
            "projected": 0,
            "already_projected": 0,
            "quarantined_null_coords": 0,
            "errors": 0
          },
          "bucket_histogram": {"1": 0, "2": 0, "9": 0},
          "quarantined_obs_ids": []
        }

        emit_manifest_<ts>.json:
        JSON

        {
          "command": "emit",
          "router_version": "v1",
          "generated_at": "2026-12-02T15:06:00Z",
          "emitted": [
            {
              "artifact_name": "1_2-gen-z-9f4a2c.yml",
              "bucket": 2,
              "register": "GEN",
              "hex_ssot": "0x01[o:KUN/i:GEN]",
              "source_obs_ids": [12, 19]
            }
          ],
          "skipped_obs_ids": [],
          "failed_obs_ids": []
        }

        Route (0.0, 0.0, 0.0) to Register 9 (INEFFABLE) only when all three coordinates are explicitly 0.0 (true zero energy).
That review is spot-on—ead9d43 gets the contract 90% of the way there, and those seven remaining items are real contradictions/gaps between the spec and the actual Sisyphus/Kuma codebase. Here is how to lock down each one so the next commit actually implements executable code cleanly.
1. Resolving the Remaining Contradictions & Gaps

    FK mismatch (observations.obs_id): In kuma_projections, observation_id must reference observations(obs_id) (FOREIGN KEY (observation_id) REFERENCES observations(obs_id) ON DELETE CASCADE), matching Sisyphus's primary observation key rather than a non-existent id column.

    Bucket 0 vs. BETWEEN 1 AND 9: Drop the "0 = unrouted" wording for persisted projections—routing always assigns 1–9 (1–8 for Bagua registers, 9 for true zero-energy INEFFABLE), so CHECK (kuma_bucket BETWEEN 1 AND 9) is exact and never contradicted.

    Raw Y vs. single 0.25x dampening: observations.inner_y stores raw clamp(coalesce(y_raw, score, 0.0), 0.0, 1.0) (un-dampened). Kuma's projection function multiplies Y by y_dampen (0.25) once, persists that dampened value in kuma_inner_y, and derives the trigram from (inner_x, kuma_inner_y, inner_z).

    Explicit prior-Y source rule: When looking up the immediately preceding row ((observed_at, obs_id) < (curr.observed_at, curr.obs_id) within the same (target_id, seed_id) or seed_id when target_id IS NULL), read the prior row's raw Y value (prev.y_raw, falling back to prev.score only when prev.y_raw IS NULL)—never pre-dampened prev.y_dampened or kuma_inner_y—so delta_pos = max(0.0, curr_raw - prev_raw) is consistent across axes before 0.25x is applied once to outer_y.

    Exact grouping key (seed_group_or_axis): Define the grouping key explicitly as (kuma_bucket, kuma_hex_ssot, lane_key) where lane_key is coalesce(seed_group, seed_id, axis)—never merging distinct seed lanes/groups into one 1_<slug>.yml.

    Executable DDL + .down.sql + automated migration: Put both CREATE TABLE IF NOT EXISTS kuma_projections and observations coordinate columns into the Python migration runner (alongside a .up.sql and .down.sql pair that drops the kuma_projections table/indexes and rolls back cleanly), backed by unit tests.

2. Executable DDL, .down.sql, and Python Migration Guard
SQL

-- 002_kuma_projections.down.sql
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 5000;

BEGIN IMMEDIATE;

DROP INDEX IF EXISTS idx_kuma_proj_emit_bucket;
DROP INDEX IF EXISTS idx_kuma_proj_obs_ver;
DROP TABLE IF EXISTS kuma_projections;
DROP INDEX IF EXISTS idx_obs_inner_xyz;

-- Note: SQLite requires table rebuild to drop columns on older versions (<3.35);
-- for SQLite >= 3.35:
ALTER TABLE observations DROP COLUMN IF EXISTS outer_z;
ALTER TABLE observations DROP COLUMN IF EXISTS outer_y;
ALTER TABLE observations DROP COLUMN IF EXISTS outer_x;
ALTER TABLE observations DROP COLUMN IF EXISTS inner_z;
ALTER TABLE observations DROP COLUMN IF EXISTS inner_y;
ALTER TABLE observations DROP COLUMN IF EXISTS inner_x;

COMMIT;

And in your Python migration module (kuma/migrations.py), apply both observations columns and kuma_projections inside one BEGIN IMMEDIATE transaction with post-backfill NULL verification:
Python

KUMA_PROJECTIONS_DDL = """
CREATE TABLE IF NOT EXISTS kuma_projections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    observation_id INTEGER NOT NULL,
    router_version TEXT NOT NULL,
    kuma_inner_x REAL NOT NULL,
    kuma_inner_y REAL NOT NULL,
    kuma_inner_z REAL NOT NULL,
    kuma_outer_x REAL NOT NULL,
    kuma_outer_y REAL NOT NULL,
    kuma_outer_z REAL NOT NULL,
    kuma_bucket INTEGER NOT NULL CHECK (kuma_bucket BETWEEN 1 AND 9),
    kuma_inner_register TEXT NOT NULL,
    kuma_outer_register TEXT NOT NULL,
    kuma_yao_inner TEXT NOT NULL,
    kuma_yao_outer TEXT NOT NULL,
    kuma_hex_code INTEGER NOT NULL CHECK (kuma_hex_code BETWEEN 0 AND 63),
    kuma_hex_ssot TEXT NOT NULL,
    kuma_reason TEXT NOT NULL,
    projected_at TEXT NOT NULL,
    emit_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (emit_status IN ('pending', 'emitted', 'skipped', 'failed')),
    emitted_at TEXT,
    emitted_artifact TEXT,
    UNIQUE (observation_id, router_version),
    FOREIGN KEY (observation_id) REFERENCES observations(obs_id) ON DELETE CASCADE
);
"""

3. Minimal Test Coverage to Pair With the Code Commit

Once you write the migration + kuma status / kuma project / kuma emit implementation, add a fast pytest suite covering:

    Idempotent migration & rollback: Running apply_migration() twice on an existing DB with observations rows succeeds with zero NULL inner coords; running .down.sql reverses cleanly.

    Single 0.25x Y dampening & deterministic outer heat: Identical observations rows projected in different batches/orders produce identical kuma_inner_y, kuma_outer_y, kuma_bucket, and kuma_hex_ssot (no double dampening).

    NULL quarantine vs. Register 9: A row with inner_x IS NULL is quarantined (quarantined_null_coords == 1, exit code 2) and never routed to Register 9, whereas (0.0, 0.0, 0.0) routes to Bucket 9 (INEFFABLE).

    Collision-free emit grouping & source_obs_ids: Different seed_id / lane_key values with the same (kuma_bucket, kuma_hex_ssot) produce distinct 1_<slug>.yml files and accurate source_obs_ids.
