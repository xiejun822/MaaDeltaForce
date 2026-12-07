from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import datetime


@dataclass
class LogEntry:
    timestamp: str
    level: str  # info | success | warning | error | phase | plan | debug
    user_text: str | None  # None means hidden in normal user view
    raw_text: str


# 纯开发调试输出（普通用户视图自动隐藏，勾选「显示详细日志」仍可查看）
_DEBUG_ONLY_PATTERNS = (
    re.compile(r"^\[Runner\].*?(日志目录|加载资源包|资源加载完成|开始执行任务:|任务结束:|使用 CDP 控制器连接)"),
    re.compile(r"^\[MaaCraft\]\s+.+?详情按钮="),
    re.compile(r"^\[MaaCraft\]\s+点击一键补齐\s*\("),
    re.compile(r"^\[MaaCraft\]\s+\S+\s+第\s+\d+\s+页未识别到列表文本"),
    re.compile(r"^\[20\d{2}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}"),
    re.compile(r"^Traceback \(most recent call last\):"),
    re.compile(r'^\s+File ".*", line \d+'),
    re.compile(r"^\s+\^+$"),
    re.compile(r"^\s+(sys\.exit|raise RuntimeError|return |ctrl = )"),
)

_RE_TASK_START = re.compile(r"═══\s*启动任务\s*\[(.+?)\]")
_RE_TASK_END = re.compile(r"═══\s*任务结束\s*\[(.+?)\]\s*\(exit=(-?\d+)\)")
_RE_PROFIT_SNAP = re.compile(r"快照时间:\s*([0-9\-:\s]+)")
_RE_PROFIT_TOP = re.compile(r"-\s*(\S+?)\((?:tech|work|medical|armor)\s*\):\s*Top1=(.+?)\s*\(([+-]?[\d,]+/h),")
_RE_BENCH_STATUS = re.compile(r"-\s*(\S+?)\((?:tech|work|medical|armor)\s*\):\s*(.+)")
_RE_ENTER_CAND = re.compile(r"进入\s+(\S+)\s+尝试第\s*(\d+)\s*候选:\s*(.+?)\s*\(([^)]+)\)")
_RE_HIT_TARGET = re.compile(r"命中目标\s+(?:tech|work|medical|armor)/(.+?)\s*\(")
_RE_BUY_TOTAL = re.compile(r"一键补齐清单总价\s*([\d,]+)")
_RE_START_CRAFT = re.compile(r"开始制造\s+(.+)$")
_RE_PREREQ = re.compile(r"自动标记排除\s+(.+?)\s*\((.+)\)")
_RE_PRICE_GUARD = re.compile(r"触发价格风控熔断，放弃\s+(.+?)\s*\((.+)\)")
_RE_CLAIM_START = re.compile(r"收取\s+(\S+)\s+完成物品")
_RE_CLAIM_OK = re.compile(r"(\S+)\s+领取成功")
_RE_SLEEP_EXIT = re.compile(r"休眠\s+([0-9:]+).*?预计\s+([0-9:]+)")
_RE_SLEEP_KEEP = re.compile(r"等待\s+([0-9:]+).*?预计\s+([0-9:]+)")
_RE_STRIP_PREFIX = re.compile(r"^\[(?:GUI|MaaCraft|ProfitPlan|CDP|Runner(?:\]\[(?:DEV|PROD))?)\]\s*")


def format_log_entry(raw_line: str) -> LogEntry:
    ts = datetime.now().strftime("%H:%M:%S")
    text = raw_line.strip()
    if not text:
        return LogEntry(timestamp=ts, level="debug", user_text=None, raw_text=raw_line)

    # 1. 纯开发噪声 -> 仅详细日志模式可见
    for pat in _DEBUG_ONLY_PATTERNS:
        if pat.search(text):
            return LogEntry(timestamp=ts, level="debug", user_text=None, raw_text=text)

    # 2. 任务起止
    m = _RE_TASK_START.search(text)
    if m:
        return LogEntry(ts, "phase", f"▸ 开始执行：{m.group(1)}", text)

    m = _RE_TASK_END.search(text)
    if m:
        label, code = m.group(1), int(m.group(2))
        if code == 0:
            return LogEntry(ts, "success", f"✓ 任务完成：{label}", text)
        return LogEntry(ts, "warning", f"■ 任务已结束：{label}", text)

    # 3. 窗口与外壳连接
    if "已匹配云游戏外壳窗口" in text or text.startswith("[CDP] 已连接"):
        return LogEntry(ts, "info", "已连接云游戏窗口", text)
    if "已匹配本地游戏窗口" in text:
        return LogEntry(ts, "info", "已连接本地游戏客户端", text)
    if "未检测到云游戏外壳窗口，正在自动启动" in text or "未检测到 CDP 云游戏外壳" in text:
        return LogEntry(ts, "info", "未检测到云游戏窗口，正在自动启动（720p）...", text)
    if "云游戏外壳已启动，等待页面加载" in text:
        return LogEntry(ts, "info", "云游戏窗口已打开，正在加载页面...", text)
    if "未找到目标窗口" in text:
        return LogEntry(ts, "error", "未检测到运行中的云游戏窗口，请先点击「启动云游戏外壳」", text)
    if "[CDP] 连接失败" in text or "控制器连接失败" in text:
        return LogEntry(ts, "error", "无法连接云游戏窗口，请确认云游戏浏览器已打开", text)

    # 4. 实时行情摘要
    if "[ProfitPlan] 快照时间:" in text:
        m = _RE_PROFIT_SNAP.search(text)
        snap = m.group(1).strip() if m else "--"
        return LogEntry(ts, "plan", f"已获取最新特勤处行情（更新时间：{snap}）", text)

    m = _RE_PROFIT_TOP.search(text)
    if m:
        dep_lbl, item_name, pph = m.group(1), m.group(2).strip(), m.group(3).strip()
        return LogEntry(ts, "plan", f"推荐方案｜{dep_lbl}：{item_name}（{pph}）", text)

    # 5. 制造台扫描与本轮结束状态
    if "当前特勤处状态" in text:
        return LogEntry(ts, "info", "当前特勤处制造状态：", text)
    if "本轮结束状态" in text:
        return LogEntry(ts, "info", "本轮执行完成，最新状态：", text)

    m = _RE_BENCH_STATUS.search(text)
    if m:
        dep_lbl, rest = m.group(1), m.group(2).split("|")[0].strip()
        rest = re.sub(r"\s+", " ", rest)
        if "仓库满" in rest:
            return LogEntry(ts, "warning", f"  · {dep_lbl}：仓库空间不足（已跳过，等待人工清仓）", text)
        if "空闲" in rest:
            return LogEntry(ts, "info", f"  · {dep_lbl}：空闲中", text)
        if "已完成" in rest:
            return LogEntry(ts, "info", f"  · {dep_lbl}：已完成，待领取", text)
        return LogEntry(ts, "info", f"  · {dep_lbl}：{rest}", text)

    # 6. 收菜、补齐与制造动作
    m = _RE_CLAIM_START.search(text)
    if m:
        return LogEntry(ts, "info", f"正在领取「{m.group(1)}」已完成产物...", text)
    m = _RE_CLAIM_OK.search(text)
    if m:
        return LogEntry(ts, "success", f"✓ 「{m.group(1)}」产物领取成功", text)

    m = _RE_ENTER_CAND.search(text)
    if m:
        dep_lbl, rank, target, meta = m.group(1), m.group(2), m.group(3).strip(), m.group(4).strip()
        suffix = f"（顺延备选 #{rank}）" if rank != "1" else ""
        return LogEntry(ts, "info", f"正在为「{dep_lbl}」安排制造：{target}（{meta}）{suffix}", text)

    m = _RE_HIT_TARGET.search(text)
    if m:
        return LogEntry(ts, "info", f"已选中制造物品：{m.group(1).strip()}", text)

    m = _RE_BUY_TOTAL.search(text)
    if m:
        return LogEntry(ts, "info", f"正在一键补齐材料（总价 {m.group(1)} 哈夫币）...", text)

    m = _RE_START_CRAFT.search(text)
    if m:
        return LogEntry(ts, "success", f"✓ 已开始制造：{m.group(1).strip()}", text)

    m = _RE_PREREQ.search(text)
    if m:
        return LogEntry(ts, "warning", f"⚠ 「{m.group(1).strip()}」暂未满足解锁条件（{m.group(2).strip()}），已自动跳过", text)

    m = _RE_PRICE_GUARD.search(text)
    if m:
        return LogEntry(ts, "warning", f"⚠ 「{m.group(1).strip()}」触发价格风控熔断（{m.group(2).strip()}），已放弃并顺延候选", text)

    # 7. 省时长休眠与保活
    m = _RE_SLEEP_EXIT.search(text)
    if m:
        return LogEntry(ts, "success", f"已退出云游戏省时长，将在 {m.group(2)} 自动重连收菜（休眠 {m.group(1)}）", text)
    m = _RE_SLEEP_KEEP.search(text)
    if m:
        return LogEntry(ts, "info", f"等待中：将在 {m.group(2)} 开始下一轮收菜（剩余 {m.group(1)}）", text)

    # 8. 通用清洗：去除内部英文标签前缀
    cleaned = _RE_STRIP_PREFIX.sub("", text).strip()
    if "已刷新实时截图:" in cleaned:
        return LogEntry(ts, "info", "已更新实时画面预览", text)

    level = "info"
    if "⚠️" in cleaned or "满仓" in cleaned or "跳过" in cleaned or "暂未" in cleaned:
        level = "warning"
    elif "❌" in cleaned or "失败" in cleaned or "错误" in cleaned or "RuntimeError" in cleaned:
        level = "error"
        cleaned = re.sub(r"^RuntimeError:\s*", "运行异常：", cleaned)
    elif "成功" in cleaned or "完成" in cleaned:
        level = "success"

    return LogEntry(ts, level, cleaned, text)


LEVEL_COLORS: dict[str, str] = {
    "info": "#E2E8F0",
    "success": "#34D399",
    "warning": "#FBBF24",
    "error": "#F87171",
    "phase": "#A78BFA",
    "plan": "#38BDF8",
    "debug": "#94A3B8",
}


def render_log_html(entry: LogEntry, *, use_raw: bool = False) -> str:
    msg = entry.raw_text if use_raw else (entry.user_text or entry.raw_text)
    color = LEVEL_COLORS.get(entry.level, "#E2E8F0")
    escaped = html.escape(msg)
    return (
        f'<span style="color:#64748B;">[{entry.timestamp}]</span> '
        f'<span style="color:{color};">{escaped}</span>'
    )
