"""Kuma schema migration and SQLite helpers."""
from __future__ import annotations

import sqlite3
from typing import Any

OBS_COORDS = {
    "inner_x": "REAL", "inner_y": "REAL", "inner_z": "REAL",
    "outer_x": "REAL", "outer_y": "REAL", "outer_z": "REAL",
}
PROJECTION_EFFECTIVE_COORDS = {
    f"kuma_effective_{space}_{axis}": "REAL"
    for space in ("inner", "outer") for axis in "xyz"
}

PROJECTIONS_DDL = """
CREATE TABLE IF NOT EXISTS kuma_projections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    observation_id INTEGER NOT NULL,
    router_version TEXT NOT NULL,
    kuma_inner_x REAL NOT NULL, kuma_inner_y REAL NOT NULL, kuma_inner_z REAL NOT NULL,
    kuma_outer_x REAL NOT NULL, kuma_outer_y REAL NOT NULL, kuma_outer_z REAL NOT NULL,
    kuma_effective_inner_x REAL NOT NULL, kuma_effective_inner_y REAL NOT NULL, kuma_effective_inner_z REAL NOT NULL,
    kuma_effective_outer_x REAL NOT NULL, kuma_effective_outer_y REAL NOT NULL, kuma_effective_outer_z REAL NOT NULL,
    kuma_y_dampen REAL NOT NULL CHECK (kuma_y_dampen BETWEEN 0.0 AND 1.0),
    kuma_bucket INTEGER NOT NULL CHECK (kuma_bucket BETWEEN 1 AND 9),
    kuma_inner_register TEXT NOT NULL, kuma_outer_register TEXT NOT NULL,
    kuma_yao_inner TEXT NOT NULL, kuma_yao_outer TEXT NOT NULL,
    kuma_hex_code INTEGER NOT NULL CHECK (kuma_hex_code BETWEEN 0 AND 63),
    kuma_hex_ssot TEXT NOT NULL, kuma_reason TEXT NOT NULL, projected_at TEXT NOT NULL,
    emit_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (emit_status IN ('pending', 'emitted', 'skipped', 'failed')),
    emitted_at TEXT, emitted_artifact TEXT,
    UNIQUE (observation_id, router_version),
    FOREIGN KEY (observation_id) REFERENCES observations(obs_id) ON DELETE CASCADE
)
"""


def _clamp(value: Any) -> float:
    try:
        val = float(value)
    except (TypeError, ValueError):
        val = 0.0
    return min(1.0, max(0.0, val))


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")}


def apply_migration(conn: sqlite3.Connection, *, busy_timeout_ms: int = 5000) -> None:
    """Idempotently add coordinates/projections and backfill them transactionally."""
    conn.row_factory = sqlite3.Row
    conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)}")
    conn.execute("PRAGMA foreign_keys = ON")
    if conn.in_transaction:
        raise RuntimeError("apply_migration requires a connection outside a transaction")
    conn.execute("BEGIN IMMEDIATE")
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"observations", "seeds", "targets", "sources"}.issubset(tables):
            raise RuntimeError("harvester schema mismatch: expected observations, seeds, targets, sources")
        for name, kind in OBS_COORDS.items():
            if name not in _columns(conn, "observations"):
                conn.execute(f"ALTER TABLE observations ADD COLUMN {name} {kind}")

        rows = conn.execute("""
            SELECT o.obs_id, o.target_id, o.seed_id, o.score, o.y_raw, o.observed_at, s.axis
            FROM observations o JOIN seeds s USING (seed_id)
            ORDER BY o.target_id, o.seed_id, o.observed_at, o.obs_id
        """).fetchall()
        previous: dict[tuple[int, str], float] = {}
        for row in rows:
            axis = row["axis"]
            raw = _clamp((row["y_raw"] if row["y_raw"] is not None else row["score"]) if axis == "Y" else row["score"])
            key = (int(row["target_id"]), str(row["seed_id"]))
            prev = previous.get(key, 0.0)
            delta = max(0.0, raw - prev)
            heat = _clamp(0.6 * raw + 0.4 * delta)
            previous[key] = raw
            inner = [0.0, 0.0, 0.0]
            outer = [0.0, 0.0, 0.0]
            idx = {"X": 0, "Y": 1, "Z": 2}[axis]
            inner[idx] = raw
            outer[idx] = heat
            conn.execute("""UPDATE observations SET inner_x=?, inner_y=?, inner_z=?,
                outer_x=?, outer_y=?, outer_z=? WHERE obs_id=?""", (*inner, *outer, row["obs_id"]))

        nulls = conn.execute("""SELECT COUNT(*) FROM observations WHERE inner_x IS NULL OR inner_y IS NULL
            OR inner_z IS NULL OR outer_x IS NULL OR outer_y IS NULL OR outer_z IS NULL""").fetchone()[0]
        if nulls:
            raise RuntimeError(f"coordinate backfill left {nulls} incomplete observation rows")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_obs_inner_xyz ON observations(inner_x, inner_y, inner_z)")
        conn.execute(PROJECTIONS_DDL)
        projection_cols = _columns(conn, "kuma_projections")
        # Upgrade existing projection tables in place. Legacy kuma_* fields are the
        # native normalized FLOAT triples; effective fields record post-transform values.
        for name, kind in PROJECTION_EFFECTIVE_COORDS.items():
            if name not in projection_cols:
                conn.execute(f"ALTER TABLE kuma_projections ADD COLUMN {name} {kind}")
        if "kuma_y_dampen" not in projection_cols:
            conn.execute("ALTER TABLE kuma_projections ADD COLUMN kuma_y_dampen REAL")
        legacy_rows = conn.execute("""
            SELECT p.id, p.kuma_inner_x, p.kuma_inner_y, p.kuma_inner_z,
                   p.kuma_outer_x, p.kuma_outer_y, p.kuma_outer_z, p.kuma_y_dampen,
                   s.y_dampen
            FROM kuma_projections p
            LEFT JOIN observations o ON o.obs_id=p.observation_id
            LEFT JOIN seeds s ON s.seed_id=o.seed_id
        """).fetchall()
        for row in legacy_rows:
            dampen = row["kuma_y_dampen"]
            if dampen is None:
                dampen = 0.25 if row["y_dampen"] else 1.0
            dampen = min(1.0, max(0.0, float(dampen)))
            raw_inner = [row[f"kuma_inner_{axis}"] for axis in "xyz"]
            raw_outer = [row[f"kuma_outer_{axis}"] for axis in "xyz"]
            effective_inner = raw_inner.copy()
            effective_outer = raw_outer.copy()
            effective_inner[1] = _clamp(effective_inner[1]) * dampen
            effective_outer[1] = _clamp(effective_outer[1]) * dampen
            conn.execute("""UPDATE kuma_projections SET kuma_y_dampen=?,
                kuma_effective_inner_x=COALESCE(kuma_effective_inner_x,?),
                kuma_effective_inner_y=COALESCE(kuma_effective_inner_y,?),
                kuma_effective_inner_z=COALESCE(kuma_effective_inner_z,?),
                kuma_effective_outer_x=COALESCE(kuma_effective_outer_x,?),
                kuma_effective_outer_y=COALESCE(kuma_effective_outer_y,?),
                kuma_effective_outer_z=COALESCE(kuma_effective_outer_z,?) WHERE id=?""",
                (dampen, *effective_inner, *effective_outer, row["id"]))
        conn.execute("CREATE INDEX IF NOT EXISTS idx_kuma_proj_obs_ver ON kuma_projections(observation_id, router_version)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_kuma_proj_emit_bucket ON kuma_projections(emit_status, kuma_bucket)")
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def status_snapshot(conn: sqlite3.Connection) -> dict[str, Any]:
    columns = _columns(conn, "observations")
    missing = sorted(set(OBS_COORDS) - columns)
    if missing:
        return {"schema_ready": False, "missing_coordinate_columns": missing}
    null_count = conn.execute("""SELECT COUNT(*) FROM observations WHERE inner_x IS NULL OR inner_y IS NULL
        OR inner_z IS NULL OR outer_x IS NULL OR outer_y IS NULL OR outer_z IS NULL""").fetchone()[0]
    by_status = {r[0]: r[1] for r in conn.execute("SELECT status, COUNT(*) FROM observations GROUP BY status")}
    projection_counts = {}
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='kuma_projections'").fetchone():
        projection_counts = {r[0]: r[1] for r in conn.execute("SELECT kuma_bucket, COUNT(*) FROM kuma_projections GROUP BY kuma_bucket")}
    return {"schema_ready": True, "null_coord_rows": null_count, "observations_by_status": by_status,
            "projection_bucket_counts": projection_counts}
