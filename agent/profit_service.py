from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedSeq

import fetch_crafting_profits as fcp
from agent.craft_service import (
    DEPARTMENTS,
    DEPARTMENT_LABELS,
    PROJECT_ROOT,
    USER_CONFIG_PATH,
    atomic_dump_yaml,
    atomic_write_json,
)


PROFIT_PLAN_PATH = PROJECT_ROOT / "config" / "profit_plan.json"
PROFIT_EXCLUDE_PATH = PROJECT_ROOT / "config" / "profit_exclude.json"
DEFAULT_EXCLUDE_NAMES = ("金.300BLK", "紫.300BLK", "蓝.300BLK", ".300 BLK")


def load_persisted_excludes(path: Path = PROFIT_EXCLUDE_PATH) -> dict[str, dict[str, Any]]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        items = data.get("items") if isinstance(data, dict) else None
        return dict(items) if isinstance(items, dict) else {}
    except Exception:
        return {}


def add_persisted_exclude(
    item_name: str,
    *,
    dep: str = "",
    reason: str = "",
    path: Path = PROFIT_EXCLUDE_PATH,
) -> None:
    """将存在制造门槛/无法生产的物品持久化标记排除，后续拉取收益方案自动跳过。"""
    cleaned = clean_recipe_name(item_name)
    if not cleaned:
        return
    existing = load_persisted_excludes(path)
    existing[cleaned] = {
        "dep": dep,
        "reason": reason.strip() or "存在制造门槛或未解锁",
        "recorded_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    payload = {
        "description": "自动记录的存在制造门槛/未解锁/人工排除的特勤处物品，联机获取收益方案时自动跳过。",
        "items": existing,
    }
    atomic_write_json(path, payload)


def clean_recipe_name(name: str) -> str:
    """去除 moligod 展示名中的零宽字符与（全新）后缀，对齐游戏内制造列表名称。"""
    cleaned = re.sub(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]", "", str(name or ""))
    cleaned = cleaned.replace("\u00a0", " ").replace("\u3000", " ").strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    cleaned = re.sub(r"[（(]全新[）)]\s*$", "", cleaned).strip()
    return cleaned


def _format_ts(ts_ms: Any) -> str:
    if isinstance(ts_ms, (int, float)) and ts_ms > 0:
        return datetime.fromtimestamp(ts_ms / 1000.0).astimezone().strftime("%Y-%m-%d %H:%M:%S")
    return "--"


def fetch_best_hourly_plan(
    *,
    level: int | str = "all",
    top_n: int = 5,
    min_hourly_profit: float = 0.0,
    exclude: list[str] | tuple[str, ...] | None = None,
    timeout: float = 15.0,
    save_path: Path = PROFIT_PLAN_PATH,
) -> dict[str, Any]:
    """
    联机拉取 moligod.com 特勤处制造快照，按每小时利润排序，
    返回每个部门（tech / work / medical / armor）的 Top N 候选制造方案并持久化到 JSON。
    """
    persisted_excludes = load_persisted_excludes()
    combined_excludes = list(DEFAULT_EXCLUDE_NAMES if exclude is None else exclude) + list(persisted_excludes.keys())
    exclude_set = {
        clean_recipe_name(x).lower()
        for x in combined_excludes
        if str(x).strip()
    }
    raw_exclude_set = {
        str(x).strip().lower()
        for x in combined_excludes
        if str(x).strip()
    }

    snapshot = fcp.fetch_snapshot(timeout=timeout)
    # 多拉一些候选，避免过滤 exclude 后不足 top_n
    grouped = fcp.recommend_best_per_place(
        snapshot,
        level=level,
        sort_by="profit_per_hour",
        complete_only=True,
        top_n=max(top_n * 3, 15),
    )

    departments_plan: dict[str, list[dict[str, Any]]] = {dep: [] for dep in DEPARTMENTS}
    for option in fcp.PLACE_OPTIONS:
        place_id = option["id"]
        dep = option["dfauto"]
        candidates: list[dict[str, Any]] = []
        for recipe in grouped.get(place_id) or []:
            raw_name = str(recipe.get("output_display_name") or recipe.get("output_name") or "").strip()
            game_name = clean_recipe_name(raw_name)
            pph = recipe.get("profit_per_hour")
            if not game_name or pph is None or float(pph) < float(min_hourly_profit):
                continue
            if raw_name.lower() in raw_exclude_set or game_name.lower() in exclude_set:
                continue
            candidates.append(
                {
                    "game_name": game_name,
                    "raw_name": raw_name,
                    "profit_per_hour": float(pph),
                    "estimated_profit": recipe.get("estimated_profit"),
                    "estimated_material_cost": recipe.get("estimated_material_cost"),
                    "period": recipe.get("period"),
                    "period_hours": recipe.get("period_hours"),
                    "required_level": recipe.get("required_level"),
                    "per_count": recipe.get("per_count"),
                    "updated_at": recipe.get("output_last_update") or recipe.get("updated_at"),
                }
            )
            if len(candidates) >= top_n:
                break
        departments_plan[dep] = candidates

    plan = {
        "source": fcp.SNAPSHOT_URL,
        "generated_at": snapshot.get("generated_at"),
        "generated_at_text": _format_ts(snapshot.get("generated_at")),
        "fetched_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "level": level,
        "sort_by": "profit_per_hour",
        "min_hourly_profit": min_hourly_profit,
        "departments": departments_plan,
    }

    atomic_write_json(save_path, plan)
    return plan


def load_cached_profit_plan(path: Path = PROFIT_PLAN_PATH) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def sync_plan_to_user_config(plan: dict[str, Any], path: Path = USER_CONFIG_PATH) -> None:
    """可选：将各部门每小时利润第 1 名同步写入 user_config.yaml（保留原注释与格式）。"""
    ryaml = YAML()
    ryaml.indent(mapping=2, sequence=4, offset=2)
    ryaml.preserve_quotes = True
    ryaml.width = 120

    with path.open("r", encoding="utf-8") as f:
        ucfg = ryaml.load(f)

    deps = plan.get("departments") or {}
    for dep in DEPARTMENTS:
        cands = deps.get(dep) or []
        if cands:
            top_name = cands[0]["game_name"]
            seq = CommentedSeq([[top_name, -1]])
            seq[0].fa.set_flow_style()
            ucfg[dep] = seq

    atomic_dump_yaml(ryaml, ucfg, path)


def print_profit_plan(plan: dict[str, Any]) -> None:
    print(
        f"[ProfitPlan] 快照时间: {plan.get('generated_at_text', '--')} | "
        f"等级: {plan.get('level', 'all')} | 排序: 每小时利润"
    )
    deps = plan.get("departments") or {}
    for dep in DEPARTMENTS:
        label = DEPARTMENT_LABELS[dep]
        cands = deps.get(dep) or []
        if not cands:
            print(f"  - {label}({dep:<7}): 无符合条件的方案")
            continue
        top = cands[0]
        backups = ", ".join(c["game_name"] for c in cands[1:3])
        backup_str = f" | 顺延备选: {backups}" if backups else ""
        print(
            f"  - {label}({dep:<7}): Top1={top['game_name']} "
            f"(+{round(top['profit_per_hour']):,}/h, 净利+{round(top.get('estimated_profit') or 0):,}, 耗时{top.get('period')})"
            f"{backup_str}"
        )
