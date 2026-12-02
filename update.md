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

        Route (0.0, 0.0, 0.0) to Register 9 (INEFFABLE) only when all three coordinates are explicitly 0.0 (true zero energy).
