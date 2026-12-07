"""MaaDeltaForce 快捷问题反馈与自动脱敏诊断打包模块（零外部依赖）。

核心能力：
1. 自动脱敏：抹除游戏 CNUID、Windows 用户名、本地绝对路径、Webhook/Token 密钥、邮箱与游戏内聊天文本；
2. 轻量打包：收集系统环境摘要、脱敏后的配置、GUI 运行日志与近期 maafw.log（截尾 ≤ 3 MB），高压缩打包为 ZIP（通常 150-400 KB）；
   严格排除 cloud-shell/cache/（云游戏登录态）与原始个人密钥；
3. 支持一键直传至 Cloudflare Worker 反馈服务（国内直连、客户端零密钥），同时支持本地导出 ZIP 与预填 GitHub Issue。
"""

from __future__ import annotations

import json
import os
import platform
import re
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from agent.craft_service import PROJECT_ROOT
from agent.updater import (
    GITHUB_REPO,
    build_url_opener,
    detect_install_mode,
    detect_local_http_proxy,
    get_current_version,
)

DEFAULT_FEEDBACK_ENDPOINT = "https://maadf-feedback.quensol.com/api/feedback"
USER_AGENT = "MaaDeltaForce-Feedback/1.0"
MAX_MAAFW_LOG_BYTES = 3 * 1024 * 1024  # 仅取最近 3 MB，足够涵盖近期完整运行与 OCR 明细
MAX_UPLOAD_ZIP_BYTES = 5 * 1024 * 1024

FEEDBACK_CATEGORIES: tuple[tuple[str, str], ...] = (
    ("bug", "功能异常 / 识别失败"),
    ("cloud", "云游戏启动 / 退出问题"),
    ("ui", "界面显示 / 交互体验"),
    ("suggestion", "功能建议 / 优化想法"),
    ("other", "其他问题"),
)

# ---------- 脱敏规则 ----------

_RE_CNUID = re.compile(r"(?i)\bCNUID\s*[:=]\s*\d+(?:_\d+)?")
_RE_WIN_USER_BS = re.compile(r"(?i)([A-Za-z]:\\Users\\)([^\\/\s\"'<>|]+)")
_RE_WIN_USER_FS = re.compile(r"(?i)([A-Za-z]:/Users/)([^\\/\s\"'<>|]+)")
_RE_WEBHOOK_URL = re.compile(
    r"https?://[^\s\"'<>]*(?:open\.feishu\.cn|open\.larksuite\.com|oapi\.dingtalk\.com|qyapi\.weixin\.qq\.com|discord(?:app)?\.com/api/webhooks|hooks\.slack\.com|webhook)[^\s\"'<>]*",
    re.IGNORECASE,
)
_RE_SECRET_PARAM = re.compile(
    r"(?i)\b(access_token|token|secret|apikey|api_key|password|passwd|cookie|authorization|sig|key)=([^&\s\"'<>]+)"
)
_RE_YAML_WEBHOOK = re.compile(r"(?im)^(\s*notify_webhook_url\s*:\s*)(.+)$")
_RE_GAME_CHAT = re.compile(r"\[(?:世界|私聊|队伍|好友|公屏)\][^\"'\r\n]{1,80}")
_RE_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")


def sanitize_text(text: str, *, app_root: Path = PROJECT_ROOT) -> str:
    """对日志或配置文本执行统一脱敏处理。"""
    if not text:
        return ""
    out = text

    # 1. 替换项目根目录（兼容正反斜杠、JSON 双反斜杠、Windows 8.3 短路径及大小写差异）
    raw_root = str(app_root)
    resolved_root = str(app_root.resolve())
    variants: list[str] = []
    for base in (resolved_root, raw_root):
        for v in (base.replace("\\", "\\\\"), base, base.replace("\\", "/")):
            if v and v not in variants:
                variants.append(v)
    variants.sort(key=len, reverse=True)
    for variant in variants:
        out = re.sub(re.escape(variant), "<APP_DIR>", out, flags=re.IGNORECASE)

    # 2. 替换当前系统用户名路径与其他 Windows Users 路径
    out = _RE_WIN_USER_BS.sub(r"\1<USER>", out)
    out = _RE_WIN_USER_FS.sub(r"\1<USER>", out)

    # 3. 抹除游戏账号 UID 水印、游戏世界聊天、Webhook URL、查询密钥与邮箱
    out = _RE_CNUID.sub("CNUID:<REDACTED>", out)
    out = _RE_GAME_CHAT.sub("[游戏聊天:<REDACTED>]", out)
    out = _RE_WEBHOOK_URL.sub("<WEBHOOK_REDACTED>", out)
    out = _RE_SECRET_PARAM.sub(r"\1=<REDACTED>", out)
    out = _RE_YAML_WEBHOOK.sub(r'\1"<REDACTED>"', out)
    out = _RE_EMAIL.sub("<EMAIL_REDACTED>", out)
    return out


def _read_tail_text(path: Path, max_bytes: int = MAX_MAAFW_LOG_BYTES) -> str:
    size = path.stat().st_size
    with path.open("rb") as f:
        if size > max_bytes:
            f.seek(size - max_bytes)
            # 丢弃可能截断的首行残片
            f.readline()
            prefix = f"[... 已自动截取末尾 {max_bytes // (1024 * 1024)} MB，原始大小 {size / (1024 * 1024):.1f} MB ...]\n"
        else:
            prefix = ""
        raw = f.read()
    return prefix + raw.decode("utf-8", errors="replace")


def find_latest_maafw_log(app_root: Path = PROJECT_ROOT, env_name: str = "prod") -> Path | None:
    candidates = [
        app_root / "debug" / env_name / "maafw.log",
        app_root / "debug" / "prod" / "maafw.log",
        app_root / "debug" / "dev" / "maafw.log",
        app_root / "debug" / "maafw.log",
    ]
    existing = [p for p in candidates if p.is_file() and p.stat().st_size > 0]
    if not existing:
        return None
    existing.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return existing[0]


def collect_system_summary(
    *,
    app_root: Path = PROJECT_ROOT,
    extra_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "app_version": get_current_version(app_root),
        "install_mode": detect_install_mode(app_root),
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "os": f"{platform.system()} {platform.release()} ({platform.version()})",
        "arch": platform.machine(),
        "python": platform.python_version(),
    }
    if extra_info:
        summary.update(extra_info)
    return summary


@dataclass
class FeedbackBundleResult:
    zip_path: Path
    size_bytes: int
    included_files: list[str]
    system_summary: dict[str, Any]


def build_feedback_bundle(
    *,
    category: str,
    title: str,
    description: str,
    contact: str = "",
    gui_log_lines: list[str] | None = None,
    include_maafw_log: bool = True,
    env_name: str = "prod",
    output_path: Path | None = None,
    app_root: Path = PROJECT_ROOT,
    extra_sys_info: dict[str, Any] | None = None,
) -> FeedbackBundleResult:
    """构建自动脱敏的诊断反馈压缩包（严禁包含 cloud-shell/cache 与个人密钥）。"""
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    if output_path is None:
        out_dir = Path(tempfile.gettempdir()) / "MaaDeltaForce_Feedback"
        out_dir.mkdir(parents=True, exist_ok=True)
        zip_path = out_dir / f"maadf_feedback_{ts}.zip"
    else:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        zip_path = output_path

    sys_summary = collect_system_summary(app_root=app_root, extra_info=extra_sys_info)
    included: list[str] = []

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        # 1. 反馈摘要
        report_payload = {
            "category": category,
            "title": title.strip(),
            "description": description.strip(),
            "contact": contact.strip(),
            "system": sys_summary,
        }
        zf.writestr(
            "feedback_report.json",
            json.dumps(report_payload, ensure_ascii=False, indent=2),
        )
        included.append("feedback_report.json")

        # 2. GUI 内存日志（脱敏）
        if gui_log_lines:
            sanitized_gui = sanitize_text("\n".join(gui_log_lines), app_root=app_root)
            zf.writestr("gui_log_sanitized.txt", sanitized_gui)
            included.append("gui_log_sanitized.txt")

        # 3. 脱敏后的配置快照（绝不包含 cloud-shell/cache）
        for rel in (
            "user_config.yaml",
            "config/gui_settings.json",
            "config/release_mode.json",
            "config/bench_state.json",
            "config/profit_exclude.json",
            "config/stash_alert.json",
        ):
            src = app_root / rel
            if src.is_file():
                try:
                    raw = src.read_text(encoding="utf-8", errors="replace")
                    zf.writestr(f"configs/{Path(rel).name}", sanitize_text(raw, app_root=app_root))
                    included.append(f"configs/{Path(rel).name}")
                except Exception:
                    pass

        # 4. 近期 maafw.log（截尾 + 脱敏）
        if include_maafw_log:
            maafw_path = find_latest_maafw_log(app_root, env_name=env_name)
            if maafw_path is not None:
                try:
                    tail = _read_tail_text(maafw_path, MAX_MAAFW_LOG_BYTES)
                    sanitized_maafw = sanitize_text(tail, app_root=app_root)
                    zf.writestr("maafw_tail_sanitized.log", sanitized_maafw)
                    included.append("maafw_tail_sanitized.log")
                except Exception:
                    pass

    return FeedbackBundleResult(
        zip_path=zip_path,
        size_bytes=zip_path.stat().st_size,
        included_files=included,
        system_summary=sys_summary,
    )


def _encode_multipart_formdata(
    fields: dict[str, str],
    file_field: tuple[str, str, bytes, str] | None = None,
) -> tuple[bytes, str]:
    boundary = f"----MaaDFFeedback{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for k, v in fields.items():
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(f'Content-Disposition: form-data; name="{k}"\r\n\r\n'.encode("utf-8"))
        chunks.append(str(v).encode("utf-8"))
        chunks.append(b"\r\n")

    if file_field is not None:
        field_name, filename, content, content_type = file_field
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(
            f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'.encode("utf-8")
        )
        chunks.append(f"Content-Type: {content_type}\r\n\r\n".encode("utf-8"))
        chunks.append(content)
        chunks.append(b"\r\n")

    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


@dataclass
class FeedbackSubmitResult:
    ok: bool
    feedback_id: str
    message: str
    received_at: str = ""
    has_attachment: bool = False


def submit_feedback_online(
    *,
    category: str,
    title: str,
    description: str,
    contact: str = "",
    bundle: FeedbackBundleResult | None = None,
    endpoint: str = DEFAULT_FEEDBACK_ENDPOINT,
    timeout: float = 25.0,
) -> FeedbackSubmitResult:
    """将反馈表单与脱敏诊断 ZIP 直传至 Cloudflare Worker 反馈服务。"""
    sys_info = bundle.system_summary if bundle else collect_system_summary()
    fields = {
        "category": category,
        "title": title.strip()[:120],
        "description": description.strip()[:6000],
        "contact": contact.strip()[:120],
        "app_version": str(sys_info.get("app_version") or ""),
        "install_mode": str(sys_info.get("install_mode") or ""),
        "os_info": str(sys_info.get("os") or ""),
    }

    file_part = None
    if bundle is not None and bundle.zip_path.is_file():
        data = bundle.zip_path.read_bytes()
        if len(data) > MAX_UPLOAD_ZIP_BYTES:
            raise RuntimeError(
                f"诊断包体积过大（{len(data) / (1024 * 1024):.1f} MB，上限 5 MB），请取消勾选底层日志后重试"
            )
        file_part = ("attachment", bundle.zip_path.name, data, "application/zip")

    body, content_type = _encode_multipart_formdata(fields, file_part)
    req = urllib.request.Request(
        endpoint,
        data=body,
        headers={
            "Content-Type": content_type,
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        },
        method="POST",
    )

    # 优先直连自定义域名（避免残留死代理/SOCKS 阻断）；若直连失败且检测到本机代理则自动走代理重试
    proxy_url = detect_local_http_proxy()
    attempts: list[str | None] = [None, proxy_url] if proxy_url else [None]
    res: dict[str, Any] | None = None
    last_err: Exception | None = None

    for prx in attempts:
        try:
            opener = build_url_opener(prx)
            with opener.open(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                res = json.loads(raw)
                break
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            try:
                err_json = json.loads(err_body)
                detail = err_json.get("error") or err_json.get("message") or err_body
            except Exception:
                detail = err_body or str(exc)
            raise RuntimeError(f"服务器拒绝提交 (HTTP {exc.code})：{detail}") from exc
        except Exception as exc:
            last_err = exc
            continue

    if res is None:
        raise RuntimeError(f"上传失败，请检查网络或使用「导出诊断包」离线发送：{last_err}") from last_err

    if not res.get("ok"):
        raise RuntimeError(str(res.get("error") or "提交失败"))

    return FeedbackSubmitResult(
        ok=True,
        feedback_id=str(res.get("id") or ""),
        message=str(res.get("message") or "反馈已收到，感谢提交！"),
        received_at=str(res.get("received_at") or ""),
        has_attachment=bool(res.get("has_attachment", False)),
    )


def build_github_issue_url(
    *,
    category: str,
    title: str,
    description: str,
    sys_summary: dict[str, Any] | None = None,
) -> str:
    """构造预填好标题与系统信息的 GitHub Issue 链接（作为离线/备选渠道）。"""
    info = sys_summary or collect_system_summary()
    cat_label = dict(FEEDBACK_CATEGORIES).get(category, category)
    issue_title = f"[{cat_label}] {title.strip()}" if title.strip() else f"[{cat_label}] 问题反馈"
    body = (
        f"### 问题描述\n{description.strip() or '（请补充问题现象与复现步骤）'}\n\n"
        f"### 运行环境\n"
        f"- 软件版本：`v{info.get('app_version', 'unknown')}`（{info.get('install_mode', 'unknown')}）\n"
        f"- 操作系统：`{info.get('os', 'Windows')}`\n"
        f"- Python：`{info.get('python', '')}`\n\n"
        f"### 诊断日志\n> 请将软件导出的脱敏诊断包 `.zip` 拖拽到此处上传。\n"
    )
    qs = urllib.parse.urlencode({"title": issue_title, "body": body})
    return f"https://github.com/{GITHUB_REPO}/issues/new?{qs}"
