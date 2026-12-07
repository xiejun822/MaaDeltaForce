from __future__ import annotations

import io
import json
import math
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any

import yaml
from rapidfuzz import fuzz
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedSeq


PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = PROJECT_ROOT / "config.yaml"
USER_CONFIG_PATH = PROJECT_ROOT / "user_config.yaml"

DEPARTMENTS = ("tech", "work", "medical", "armor")
DEPARTMENT_LABELS = {
    "tech": "技术中心",
    "work": "工作台",
    "medical": "制药台",
    "armor": "防具台",
}

# config.yaml 基准分辨率为 1920x1080，MaaFramework 统一坐标空间为 1280x720
SCALE_1080_TO_720 = 720.0 / 1080.0


def scale_val(v: int | float) -> int:
    return int(round(v * SCALE_1080_TO_720))


def scale_point(pt: list[int] | tuple[int, int]) -> list[int]:
    return [scale_val(pt[0]), scale_val(pt[1])]


def scale_roi(x: int, y: int, w: int, h: int, pad: int = 0) -> list[int]:
    sx = max(0, scale_val(x) - pad)
    sy = max(0, scale_val(y) - pad)
    sw = scale_val(w) + pad * 2
    sh = scale_val(h) + pad * 2
    return [sx, sy, sw, sh]


def atomic_write_text(path: Path, content: str, encoding: str = "utf-8") -> None:
    """原子写文本：先写入同目录临时文件并 fsync，再 os.replace 覆盖，防止多进程竞争或强杀导致文件截断。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="\n") as f:
            f.write(content)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        last_err: OSError | None = None
        for attempt in range(6):
            try:
                os.replace(tmp_path, path)
                return
            except PermissionError as exc:
                last_err = exc
                time.sleep(0.05 * (attempt + 1))
        if last_err is not None:
            raise last_err
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def atomic_write_json(path: Path, data: Any, *, indent: int = 2) -> None:
    text = json.dumps(data, ensure_ascii=False, indent=indent)
    atomic_write_text(path, text, encoding="utf-8")


def atomic_dump_yaml(ryaml: YAML, data: Any, path: Path) -> None:
    """先序列化到内存缓冲区再原子落盘，避免序列化失败时破坏原有配置文件。"""
    buf = io.StringIO()
    ryaml.dump(data, buf)
    atomic_write_text(path, buf.getvalue(), encoding="utf-8")


def load_static_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_user_config(path: Path = USER_CONFIG_PATH) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def get_720p_coords(static_cfg: dict[str, Any]) -> dict[str, Any]:
    raw = static_cfg["departments_coords"]
    dash_720: dict[str, dict[str, Any]] = {}
    for dep, dc in raw["dash_page"].items():
        fx, fy = dc["free"]
        fw, fh = dc["free_size"]
        tx, ty = dc["timmer"]
        tw, th = dc["timmer_size"]
        dash_720[dep] = {
            "free_roi": scale_roi(fx, fy, fw, fh, pad=6),
            "click_point": scale_point([fx + fw // 2, fy + fh // 2]),
            "timer_roi": scale_roi(tx, ty, tw, th, pad=6),
        }

    return {
        "dash_page": dash_720,
        "list_black_spot": scale_point(raw.get("list_black_spot", [110, 540])),
    }


def resolve_wait_list(
    static_cfg: dict[str, Any], user_cfg: dict[str, Any]
) -> dict[str, tuple[str, str] | None]:
    wait_list: dict[str, tuple[str, str] | None] = {dep: None for dep in DEPARTMENTS}
    for dep in DEPARTMENTS:
        entries = user_cfg.get(dep)
        if not entries:
            continue
        target_name = entries[0][0]
        found = None
        for category, items in static_cfg["departments"][dep].items():
            if target_name in items:
                found = (category, target_name)
                break
        if found is None:
            raise ValueError(f"user_config.yaml 中 {dep} 的物品名未在 config.yaml 中找到: {target_name}")
        wait_list[dep] = found
    return wait_list


def consume_queue_item(department: str, path: Path = USER_CONFIG_PATH) -> None:
    """制造成功后按原 DeltaForceSS 规则扣减 user_config.yaml 中对应部门的首个物品数量。"""
    ryaml = YAML()
    ryaml.indent(mapping=2, sequence=4, offset=2)
    ryaml.preserve_quotes = True
    ryaml.width = 120

    with path.open("r", encoding="utf-8") as f:
        ucfg = ryaml.load(f)

    if not ucfg or not ucfg.get(department):
        return

    first_item = ucfg[department][0]
    quantity = int(first_item[1])
    if quantity in (0, 1):
        ucfg[department].pop(0)
    elif quantity > 1:
        first_item[1] = quantity - 1
    # quantity < 0 (如 -1) 表示无限循环制造，保持不变

    for key in ucfg:
        if isinstance(ucfg[key], list) and not ucfg[key]:
            ucfg[key] = None
        elif isinstance(ucfg[key], CommentedSeq):
            for item in ucfg[key]:
                if isinstance(item, list):
                    item.fa.set_flow_style()

    atomic_dump_yaml(ryaml, ucfg, path)


def normalize_ocr_text(text: str) -> str:
    cleaned = re.sub(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]", "", str(text or ""))
    cleaned = cleaned.replace("\u00a0", " ").replace("\u3000", " ")
    cleaned = cleaned.replace("番", "盔").replace("×", "x").replace("X", "X")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def best_match_item(ocr_text: str, reference: list[str]) -> tuple[str | None, float]:
    cleaned = normalize_ocr_text(ocr_text)
    if not cleaned:
        return None, 0.0
    max_score = 0.0
    best_item = None
    for item in reference:
        norm_item = normalize_ocr_text(item)
        score = float(fuzz.ratio(cleaned, norm_item))
        if score > max_score:
            max_score = score
            best_item = item
    return best_item, max_score


def parse_remain_seconds(time_text: str | None) -> int | None:
    if not time_text:
        return None
    m = re.search(r"(\d{1,2})\s*[:：]\s*(\d{2})\s*[:：]\s*(\d{2})", time_text)
    if not m:
        return None
    hh, mm, ss = int(m.group(1)), int(m.group(2)), int(m.group(3))
    return hh * 3600 + mm * 60 + ss


def parse_price(price_text: str | None) -> int | None:
    if not price_text:
        return None
    digits = re.sub(r"[^\d]", "", price_text)
    if not digits:
        return None
    return int(digits)


def evaluate_buy_price_guard(
    actual_price: int | None,
    *,
    estimated_cost: float | None = None,
    estimated_profit: float | None = None,
    max_cost_ratio: float = 1.25,
    min_net_profit: float = 0.0,
) -> tuple[bool, str]:
    """
    校验「一键补齐」弹窗实测总价是否在安全风控范围内：
    - 实测总价为「缺失材料」补购价，若 <= 估算总成本说明无溢价风险；
    - 若超出估算总成本，按比例上限 (max_cost_ratio) 与折算净利下限 (min_net_profit) 双重熔断，
      防止市场突发扫货飙价导致亏损下单。
    """
    if actual_price is None or actual_price <= 0:
        return False, f"价格异常/含不可购材料 (price={actual_price})"

    has_est_cost = (
        isinstance(estimated_cost, (int, float))
        and math.isfinite(estimated_cost)
        and float(estimated_cost) > 0.0
    )
    if not has_est_cost:
        return True, ""

    est_cost_val = float(estimated_cost)
    if max_cost_ratio > 0:
        max_allowed = est_cost_val * float(max_cost_ratio)
        if actual_price > max_allowed:
            return (
                False,
                f"补齐总价 {actual_price:,} 超过估算成本上限 {round(max_allowed):,} "
                f"(估算成本 {round(est_cost_val):,} × {max_cost_ratio:.2f})",
            )

    if (
        actual_price > est_cost_val
        and isinstance(estimated_profit, (int, float))
        and math.isfinite(estimated_profit)
    ):
        overrun = actual_price - est_cost_val
        adjusted_profit = float(estimated_profit) - overrun
        if adjusted_profit < float(min_net_profit):
            return (
                False,
                f"材料涨价导致预估净利跌破下限 (实价 {actual_price:,}，估算成本 {round(est_cost_val):,}，"
                f"折算净利 {round(adjusted_profit):,} < {round(min_net_profit):,})",
            )

    return True, ""
