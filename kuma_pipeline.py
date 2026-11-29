from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any
import yaml

DATA_ROOT = Path("/home/kuro/data")
DEPOT_DIR = DATA_ROOT / "depot"
SIDECARS_DIR = DATA_ROOT / "sidecars"

SURF_SPECS: dict[str, dict[str, Any]] = {
    "BS": {"char_limit": 300, "enforce_budget": True},
    "MA": {"char_limit": 500, "enforce_budget": False},
}


def norm_surf(raw: str) -> str:
    s = (raw or "").strip().upper()
    mapping = {
        "BS": "BS",
        "BSKY": "BS",
        "BLUESKY": "BS",
        "MA": "MA",
        "MASTODON": "MA",
        "MASTO": "MA",
    }
    if s not in mapping:
        raise ValueError(f"Unsupported mini surface alias: {raw!r}")
    return mapping[s]


def load_precursor_1(item_id: str, depot_dir: Path = DEPOT_DIR) -> dict[str, Any]:
    path = (Path(depot_dir) / f"1_{item_id}.yml").resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Missing Stage 1 precursor: {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Invalid precursor mapping in {path}")
    data["_source_file"] = path.name
    return data


def build_stage2_edit(
    precursor: dict[str, Any],
    tier: str = "atomic",
    *,
    quote_text: str | None = None,
    closer_text: str | None = None,
) -> dict[str, Any]:
    clean_tier = (tier or "atomic").strip().lower()
    if clean_tier not in ("atomic", "fancy"):
        raise ValueError(f"Unsupported tier: {tier!r}")

    obs_list = precursor.get("observations") or []
    base_body = ""
    if obs_list and isinstance(obs_list, list) and isinstance(obs_list[0], dict):
        base_body = str(obs_list[0].get("excerpt") or obs_list[0].get("q_term") or "").strip()
    if not base_body:
        trend = precursor.get("trend") or {}
        base_body = f"Signal sweep {trend.get('hexagram_code', 'Gua_01_Qian')} velocity={trend.get('trend_velocity', 0.0):.3f}"

    q_clean = quote_text.strip() if isinstance(quote_text, str) and quote_text.strip() else None
    c_clean = closer_text.strip() if isinstance(closer_text, str) and closer_text.strip() else None
    if q_clean and c_clean and q_clean == c_clean:
        raise ValueError("Duplicate text across 'quote' and 'closer' slots is forbidden")

    item_id = str(precursor.get("id") or "item").strip()
    return {
        "stage": 2,
        "id": item_id,
        "parent_precursor": precursor.get("_source_file") or f"1_{item_id}.yml",
        "tier": clean_tier,
        "edited_body": base_body,
        "quote": q_clean,
        "closer": c_clean,
        "closer_applied": bool(c_clean),
        "tags": ["#DarkerSide0Passion", "#DS0P"],
        "gates": {
            "allow_template_to_publish": False,
            "web_sense_eligible": False,
        },
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


def write_stage2_yaml(edit_doc: dict[str, Any], depot_dir: Path = DEPOT_DIR) -> Path:
    depot_dir.mkdir(parents=True, exist_ok=True)
    out = (Path(depot_dir) / f"2_{edit_doc['id']}_{edit_doc['tier']}.yaml").resolve()
    out.write_text(yaml.safe_dump(edit_doc, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return out


def render_mini_payload(edit_doc: dict[str, Any], surf_code: str) -> tuple[dict[str, Any], dict[str, Any]]:
    surf = norm_surf(surf_code)
    spec = SURF_SPECS[surf]
    limit = int(spec["char_limit"])
    enforce = bool(spec["enforce_budget"])

    parts: list[str] = [str(edit_doc.get("edited_body") or "").strip()]
    if edit_doc.get("quote"):
        parts.append(str(edit_doc["quote"]).strip())
    if edit_doc.get("closer"):
        parts.append(str(edit_doc["closer"]).strip())
    tags = [str(t).strip() for t in (edit_doc.get("tags") or []) if str(t).strip()]
    if tags:
        parts.append(" ".join(tags))

    text = "\n\n".join(p for p in parts if p)
    pruned: list[str] = []

    if enforce and len(text) > limit:
        # Drop optional quote first on strict-budget surfaces (e.g. BS 300-char limit)
        if edit_doc.get("quote"):
            pruned.append("quote")
            parts_no_q = [str(edit_doc.get("edited_body") or "").strip()]
            if edit_doc.get("closer"):
                parts_no_q.append(str(edit_doc["closer"]).strip())
            if tags:
                parts_no_q.append(" ".join(tags))
            text = "\n\n".join(p for p in parts_no_q if p)

        if len(text) > limit:
            pruned.append("body_trim")
            text = text[:limit].rstrip()

    char_count = len(text)
    passed = (char_count <= limit) if enforce else True

    payload = {
        "stage": 3,
        "id": edit_doc["id"],
        "source_tier": edit_doc["tier"],
        "surf": surf,
        "text": text,
        "tags": tags,
        "gates": {
            "allow_template_to_publish": False,
            "web_sense_eligible": False,
        },
        "banked_at": datetime.now(timezone.utc).isoformat(),
    }
    audit = {
        "surf": surf,
        "char_count": char_count,
        "char_limit": limit,
        "enforce_budget": enforce,
        "pruned": pruned,
        "passed": passed,
    }
    return payload, audit


def bank_stage3_json(
    edit_doc: dict[str, Any],
    surf_code: str,
    depot_dir: Path = DEPOT_DIR,
) -> Path:
    depot_dir.mkdir(parents=True, exist_ok=True)
    surf = norm_surf(surf_code)
    payload, audit = render_mini_payload(edit_doc, surf)
    doc = {"payload": payload, "audit": audit}
    out = (Path(depot_dir) / f"3_{edit_doc['id']}_{surf}.json").resolve()
    out.write_text(json.dumps(doc, indent=2, ensure_ascii=False), encoding="utf-8")
    return out