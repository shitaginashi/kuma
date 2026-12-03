"""Kuma status/project/emit CLI. All generated artifacts remain non-publishable."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys
from typing import Any
import yaml

from .migrations import apply_migration, status_snapshot
from .projection import ROUTER_VERSION, projection_record, route

EXIT_RUNTIME = 1
EXIT_VALIDATION = 2
EXIT_DB = 22


def _connect(path: Path, *, readonly: bool = False) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path.resolve()}?mode=ro" if readonly else path, uri=readonly, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _manifest(args: argparse.Namespace, data: dict[str, Any]) -> None:
    data.setdefault("manifest_version", "1.0")
    data.setdefault("command", args.command)
    data.setdefault("router_version", ROUTER_VERSION)
    data.setdefault("generated_at", _timestamp())
    print(json.dumps(data, sort_keys=True) if args.format == "json" else
          yaml.safe_dump(data, sort_keys=False, allow_unicode=True).rstrip())


def _coords(row: sqlite3.Row, prefix: str) -> tuple[float, float, float]:
    vals = tuple(row[f"{prefix}_{axis}"] for axis in "xyz")
    if any(v is None for v in vals):
        raise ValueError(f"observation {row['obs_id']} has NULL {prefix} coordinates")
    return tuple(float(v) for v in vals)  # type: ignore[return-value]


def _projection_from_row(row: sqlite3.Row) -> dict[str, Any]:
    def triple(prefix: str) -> list[float]:
        values = [row[f"{prefix}_{axis}"] for axis in "xyz"]
        if any(value is None for value in values):
            raise ValueError(f"projection {row['id']} has incomplete {prefix} FLOAT coordinates")
        return [float(value) for value in values]

    return {
        "router_version": row["router_version"],
        "native": {"inner_xyz": triple("kuma_inner"), "outer_xyz": triple("kuma_outer")},
        "routed": {"inner_xyz": triple("kuma_effective_inner"),
                   "outer_xyz": triple("kuma_effective_outer"), "y_dampen": float(row["kuma_y_dampen"])},
        "bagua": {"bucket": int(row["kuma_bucket"]),
                  "inner": {"register": row["kuma_inner_register"], "yao": [int(x) for x in row["kuma_yao_inner"].split(",")]},
                  "outer": {"register": row["kuma_outer_register"], "yao": [int(x) for x in row["kuma_yao_outer"].split(",")]}},
        "hex": {"code": int(row["kuma_hex_code"]), "ssot": row["kuma_hex_ssot"]},
        "reason": row["kuma_reason"],
    }


def do_status(args: argparse.Namespace) -> int:
    if not args.db.is_file():
        print(f"database not found: {args.db}", file=sys.stderr)
        return 20
    try:
        with _connect(args.db, readonly=True) as conn:
            snap = status_snapshot(conn)
        _manifest(args, {"db_path": str(args.db), **snap})
        return EXIT_VALIDATION if snap.get("null_coord_rows", 0) else 0
    except sqlite3.Error as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_DB


def do_project(args: argparse.Namespace) -> int:
    if not args.db.is_file():
        print(f"database not found: {args.db}", file=sys.stderr)
        return 20
    conn: sqlite3.Connection | None = None
    try:
        conn = _connect(args.db)
        apply_migration(conn)
        axis_filter = " AND s.axis=?" if args.axis else ""
        params: list[Any] = []
        sql = """SELECT o.*, s.axis, s.lane, s.y_dampen FROM observations o
                 JOIN seeds s USING(seed_id) WHERE o.status='SCORED'""" + axis_filter + " ORDER BY o.observed_at,o.obs_id LIMIT ?"
        if args.axis:
            params.append(args.axis)
        params.append(args.limit)
        rows = conn.execute(sql, params).fetchall()
        counts = {"evaluated": 0, "projected": 0, "already_projected": 0,
                  "quarantined_null_coords": 0, "errors": 0}
        hist: dict[str, int] = {str(i): 0 for i in range(1, 10)}
        quarantined: list[int] = []
        conn.execute("BEGIN IMMEDIATE")
        for row in rows:
            counts["evaluated"] += 1
            try:
                inner, outer = _coords(row, "inner"), _coords(row, "outer")
            except (ValueError, KeyError):
                counts["quarantined_null_coords"] += 1
                quarantined.append(row["obs_id"])
                continue
            exists = conn.execute("SELECT 1 FROM kuma_projections WHERE observation_id=? AND router_version=?",
                                  (row["obs_id"], ROUTER_VERSION)).fetchone()
            if exists and not args.force:
                counts["already_projected"] += 1
                continue
            dampen = 0.25 if row["y_dampen"] else 1.0
            routed = route(inner, outer, y_dampen=dampen)
            if exists:
                conn.execute("DELETE FROM kuma_projections WHERE observation_id=? AND router_version=?",
                              (row["obs_id"], ROUTER_VERSION))
            conn.execute("""INSERT INTO kuma_projections (
                observation_id,router_version,kuma_inner_x,kuma_inner_y,kuma_inner_z,
                kuma_outer_x,kuma_outer_y,kuma_outer_z,
                kuma_effective_inner_x,kuma_effective_inner_y,kuma_effective_inner_z,
                kuma_effective_outer_x,kuma_effective_outer_y,kuma_effective_outer_z,kuma_y_dampen,
                kuma_bucket,kuma_inner_register,kuma_outer_register,kuma_yao_inner,kuma_yao_outer,
                kuma_hex_code,kuma_hex_ssot,kuma_reason,projected_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (row["obs_id"], ROUTER_VERSION, *routed.inner, *routed.outer,
                 *routed.effective_inner, *routed.effective_outer, routed.y_dampen, routed.bucket,
                 routed.inner_register, routed.outer_register, ",".join(map(str, routed.yao_inner)),
                 ",".join(map(str, routed.yao_outer)), routed.hex_code, routed.hex_ssot,
                 routed.reason, _timestamp()))
            counts["projected"] += 1
            hist[str(routed.bucket)] += 1
        conn.commit()
        _manifest(args, {"counts": counts, "bucket_histogram": hist,
                         "quarantined_obs_ids": quarantined,
                         "eligibility_note": "Only SCORED rows are considered; PENDING rows are never resolved by Kuma."})
        return EXIT_VALIDATION if quarantined else 0
    except (sqlite3.Error, RuntimeError) as exc:
        if conn is not None:
            conn.rollback()
        print(str(exc), file=sys.stderr)
        return EXIT_DB
    finally:
        if conn is not None:
            conn.close()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-") or "precursor"


def _identity_digest(projection: dict[str, Any], *, observation_id: int, lane: str) -> str:
    canonical = json.dumps({"observation_id": observation_id, "lane": lane, "projection": projection},
                           sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:10]


def do_emit(args: argparse.Namespace) -> int:
    if not args.db.is_file():
        print(f"database not found: {args.db}", file=sys.stderr)
        return 20
    conn: sqlite3.Connection | None = None
    try:
        conn = _connect(args.db)
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='kuma_projections'").fetchone():
            raise RuntimeError("kuma_projections is not migrated")
        query = """SELECT p.*,o.seed_id,s.axis,s.lane,t.text_excerpt,t.url
                   FROM kuma_projections p JOIN observations o ON o.obs_id=p.observation_id
                   JOIN seeds s USING(seed_id) JOIN targets t ON t.target_id=o.target_id
                   WHERE p.emit_status='pending'"""
        filters: list[str] = []
        params: list[Any] = []
        if args.register:
            filters.append("p.kuma_bucket=?"); params.append(args.register)
        if args.axis:
            filters.append("s.axis=?"); params.append(args.axis)
        if filters:
            query += " AND " + " AND ".join(filters)
        query += " ORDER BY p.observation_id LIMIT ?"; params.append(args.limit)
        rows = conn.execute(query, params).fetchall()
        args.out_dir.mkdir(parents=True, exist_ok=True)
        emitted: list[dict[str, Any]] = []
        skipped: list[int] = []
        conn.execute("BEGIN IMMEDIATE")
        for row in rows:
            obs_id = int(row["observation_id"])
            lane = str(row["lane"] or row["seed_id"] or row["axis"])
            record = _projection_from_row(row)
            digest = _identity_digest(record, observation_id=obs_id, lane=lane)
            precursor_id = args.precursor_id or _slug(
                f"{record['bagua']['bucket']}-{record['bagua']['inner']['register']}-{record['hex']['code']}-{row['axis']}-{lane}-{digest}")
            if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", precursor_id):
                raise ValueError("precursor id must be lowercase hyphenated alphanumeric")
            filename = f"1_{precursor_id}.yml"
            path = args.out_dir / filename
            doc = {
                "schema": "ds0p_precursor_v1", "stage": 1, "id": precursor_id,
                "motif": precursor_id, "surface": str(row["url"] or "unknown"), "milestone": "raw",
                "body": str(row["text_excerpt"] or ""), "quote_cue": {"library": None, "key": None},
                "_bagua_projection": record,
                "_analysis_meta": {"source_obs_ids": [obs_id], "seed_id": row["seed_id"],
                                   "lane": lane, "axis": row["axis"], "mock": False,
                                   "projection_identity_sha256_10": digest},
                "_gates": {"allow_template_to_publish": False, "web_sense_eligible": False},
                "publication_status": "internal_only",
            }
            content = yaml.safe_dump(doc, sort_keys=False, allow_unicode=True).encode("utf-8")
            artifact_digest = hashlib.sha256(content).hexdigest()
            if args.dry_run:
                skipped.append(obs_id)
            else:
                path.write_bytes(content)
                conn.execute("UPDATE kuma_projections SET emit_status='emitted',emitted_at=?,emitted_artifact=? WHERE id=?",
                             (_timestamp(), str(path), row["id"]))
                emitted.append({"artifact_name": filename, "path": str(path), "sha256": artifact_digest,
                                "bucket": record["bagua"]["bucket"], "hex": record["hex"],
                                "projection_identity_sha256_10": digest, "source_obs_ids": [obs_id]})
        conn.rollback() if args.dry_run else conn.commit()
        _manifest(args, {"dry_run": args.dry_run, "emitted": emitted, "skipped_obs_ids": skipped,
                         "failed_obs_ids": [], "publication": "all emitted artifacts are internal-only; Kuma never grants publish eligibility"})
        return 0
    except (sqlite3.Error, RuntimeError, ValueError, OSError) as exc:
        if conn is not None:
            conn.rollback()
        print(str(exc), file=sys.stderr)
        return EXIT_VALIDATION if isinstance(exc, ValueError) else EXIT_DB
    finally:
        if conn is not None:
            conn.close()


def do_mock(args: argparse.Namespace) -> int:
    """Generate a deterministic, explicitly synthetic projection fixture without a DB."""
    args.out_dir.mkdir(parents=True, exist_ok=True)
    ident = args.precursor_id or "kuma-mock-fixture"
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", ident):
        print("precursor id must be lowercase hyphenated alphanumeric", file=sys.stderr)
        return EXIT_VALIDATION
    routed = route((0.2, 0.8, 0.2), (0.7, 0.3, 0.2), y_dampen=0.25)
    record = projection_record(routed)
    doc = {"schema": "ds0p_precursor_v1", "stage": 1, "id": ident, "motif": "mock",
           "surface": "unknown", "milestone": "raw", "body": "Synthetic Kuma fixture for downstream integration tests.",
           "quote_cue": {"library": None, "key": None}, "_bagua_projection": record,
           "_analysis_meta": {"source_obs_ids": [], "mock": True, "router_version": ROUTER_VERSION},
           "_gates": {"allow_template_to_publish": False, "web_sense_eligible": False},
           "publication_status": "internal_only"}
    path = args.out_dir / f"1_{ident}.yml"
    path.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    _manifest(args, {"mock": True, "artifact_name": path.name, "path": str(path),
                     "source_obs_ids": [], "publication": "prohibited"})
    return 0


def _add_common_options(parser: argparse.ArgumentParser, *, suppress_defaults: bool = False) -> None:
    default = argparse.SUPPRESS if suppress_defaults else None
    parser.add_argument("--data-root", type=Path, default=default if suppress_defaults else Path("/home/kuro/data"))
    parser.add_argument("--out-dir", type=Path, default=default)
    parser.add_argument("--limit", type=int, default=default if suppress_defaults else 5)
    parser.add_argument("--register", type=int, choices=range(1, 9), default=default)
    parser.add_argument("--axis", choices=("X", "Y", "Z"), default=default)
    parser.add_argument("--precursor-id", default=default)
    parser.add_argument("--dry-run", action="store_true", default=default if suppress_defaults else False)
    parser.add_argument("--format", choices=("yaml", "json"), default=default if suppress_defaults else "yaml")
    parser.add_argument("--force", action="store_true", default=default if suppress_defaults else False,
                        help="Recompute this router version's projection; never bypasses publication gates")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="kuma")
    _add_common_options(parser)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("status", "project", "emit", "mock"):
        child = sub.add_parser(name)
        _add_common_options(child, suppress_defaults=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.limit < 1:
        parser.error("--limit must be positive")
    args.db = args.data_root / "harvester.db"
    if args.out_dir is None:
        args.out_dir = args.data_root / "depot" / "staging"
    return {"status": do_status, "project": do_project, "emit": do_emit, "mock": do_mock}[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
