from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import subprocess
from typing import Any
import yaml

DATA_ROOT = Path("/home/kuro/data")
KUMA_ROOT = Path(__file__).resolve().parent
HARV_DB = DATA_ROOT / "harvester.db"
TAX_DB = DATA_ROOT / "taxonomy.db"
DEPOT_DIR = DATA_ROOT / "depot"
SIDECARS_DIR = DATA_ROOT / "sidecars"
TREND_MANIFEST = KUMA_ROOT / "trend" / "Cargo.toml"

SURF_MAP: dict[str, str] = {
    "MA": "MA",
    "MASTODON": "MA",
    "BS": "BS",
    "BSKY": "BS",
    "RSS": "RSS",
}


def norm_surf(val: str) -> str:
    code = (val or "").strip().upper()
    if code not in SURF_MAP:
        raise ValueError(f"Unknown surface alias: {val!r}")
    return SURF_MAP[code]


def open_ro(path: Path) -> sqlite3.Connection | None:
    if not path.is_file():
        return None
    conn = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def load_sidecars_ro(sidecars_dir: Path = SIDECARS_DIR) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for fname in ("branding.yml", "ds0p.yml", "kjv.yml"):
        p = sidecars_dir / fname
        if p.is_file():
            out[fname] = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    return out


def pull_pending_obs(harv_db: Path = HARV_DB, limit: int = 50) -> list[dict[str, Any]]:
    conn = open_ro(harv_db)
    if conn is None:
        return []
    try:
        rows = conn.execute(
            """
            SELECT o.obs_id, o.tgt_id, o.seed_id, o.status, o.score, o.observed_at,
                   src.surf, tgt.ext_id, tgt.handle, tgt.url, tgt.excerpt,
                   sd.x_myth, sd.y_trns, sd.z_tool, sd.id_ref, sd.q_term
            FROM t_obs o
            JOIN t_tgt tgt ON o.tgt_id = tgt.tgt_id
            JOIN t_src src ON tgt.src_id = src.src_id
            JOIN t_seed sd ON o.seed_id = sd.seed_id
            WHERE o.status = 'PENDING'
            ORDER BY o.obs_id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        items: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["surf"] = norm_surf(str(d.get("surf") or "RSS"))
            items.append(d)
        return items
    finally:
        conn.close()


def run_bear_fsm(candidates: list[dict[str, Any]], run_id: str) -> dict[str, Any]:
    if not TREND_MANIFEST.is_file():
        return {
            "run_id": run_id,
            "hexagram_code": "Wuji",
            "trend_velocity": 0.0,
            "qualified_count": 0,
            "ranked_candidates": [],
        }

    staged = [
        {
            "sample_uid": f"obs_{c['obs_id']}",
            "surf": c["surf"],
            "seed_id": c["seed_id"],
            "x_myth": c["x_myth"],
            "y_trns": c["y_trns"],
            "z_tool": c["z_tool"],
            "id_ref": c["id_ref"],
            "title": str(c.get("q_term") or ""),
            "raw_body": c.get("excerpt"),
            "score": float(c.get("score") or 0.0),
            "credit_uri": str(c.get("url") or ""),
        }
        for c in candidates
    ]

    in_json = KUMA_ROOT / ".bear_candidates.tmp.json"
    in_json.write_text(json.dumps(staged, ensure_ascii=False), encoding="utf-8")
    try:
        proc = subprocess.run(
            [
                "cargo",
                "run",
                "--quiet",
                "--manifest-path",
                str(TREND_MANIFEST),
                "--",
                "--run-id",
                run_id,
                "--input",
                str(in_json),
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        return json.loads(proc.stdout)
    finally:
        if in_json.exists():
            in_json.unlink()


def write_precursor_1(
    precursor_id: str,
    sweep_report: dict[str, Any],
    raw_obs: list[dict[str, Any]],
    depot_dir: Path = DEPOT_DIR,
) -> Path:
    depot_dir.mkdir(parents=True, exist_ok=True)
    out_path = depot_dir / f"1_{precursor_id}.yml"
    doc = {
        "stage": 1,
        "id": precursor_id,
        "emitted_at": datetime.now(timezone.utc).isoformat(),
        "gates": {
            "allow_template_to_publish": False,
            "web_sense_eligible": False,
        },
        "trend": sweep_report,
        "observations": raw_obs,
    }
    out_path.write_text(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return out_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Kuma precursor bridge (t_obs -> 1_<id>.yml)")
    parser.add_argument("--precursor-id", default="kuma_p0_batch")
    parser.add_argument("--limit", type=int, default=25)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    _ = load_sidecars_ro()
    obs = pull_pending_obs(limit=args.limit)
    report = run_bear_fsm(obs, run_id=args.precursor_id)

    if args.dry_run:
        print(f"[DRY-RUN] pending_obs={len(obs)} qualified={report.get('qualified_count', 0)} hex={report.get('hexagram_code')}")
        return

    written = write_precursor_1(args.precursor_id, report, obs)
    print(f"[EMIT_1] {written} (obs={len(obs)}, qualified={report.get('qualified_count', 0)})")


if __name__ == "__main__":
    main()