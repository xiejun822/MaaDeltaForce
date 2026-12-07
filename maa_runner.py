from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from maa.controller import (
    CustomController,
    MaaWin32InputMethodEnum,
    MaaWin32ScreencapMethodEnum,
    Win32Controller,
)
from maa.resource import Resource
from maa.tasker import Tasker
from maa.toolkit import Toolkit

from agent.actions import BlackSiteCraftOrchestrator, BlackSiteFetchProfitsAction
from cdp_controller import CdpCloudController


PROJECT_ROOT = Path(__file__).resolve().parent
RESOURCE_DIR = PROJECT_ROOT / "resource"

AUTO_LAUNCH_TASKS = {
    "CloudStartEntry",
    "EnterBlackSiteEntry",
    "BlackSiteAutoCraftEntry",
    "BlackSiteCraftLoopEntry",
    "BlackSiteProfitCraftEntry",
    "BlackSiteProfitLoopEntry",
}


class StaticImageController(CustomController):
    """离线测试用控制器：用本地静态截图验证 MaaFramework Pipeline 与 PP-OCRv6。"""

    def __init__(self, image_path: Path) -> None:
        super().__init__()
        self._img = cv2.imread(str(image_path))
        if self._img is None:
            raise FileNotFoundError(f"无法读取测试图片: {image_path}")

    def connect(self) -> bool:
        return True

    def request_uuid(self) -> str:
        return "static-image-test"

    def screencap(self) -> np.ndarray:
        return self._img.copy()

    def click(self, x: int, y: int) -> bool:
        print(f"[StaticImageController] click({x}, {y})")
        return True

    def touch_down(self, contact: int, x: int, y: int, pressure: int) -> bool:
        print(f"[StaticImageController] touch_down({contact}, {x}, {y})")
        return True

    def touch_move(self, contact: int, x: int, y: int, pressure: int) -> bool:
        return True

    def touch_up(self, contact: int) -> bool:
        return True

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration: int) -> bool:
        print(f"[StaticImageController] swipe({x1},{y1} -> {x2},{y2}, {duration}ms)")
        return True

    def key_down(self, keycode: int) -> bool:
        print(f"[StaticImageController] key_down({keycode})")
        return True

    def key_up(self, keycode: int) -> bool:
        return True

    def click_key(self, keycode: int) -> bool:
        print(f"[StaticImageController] click_key({keycode})")
        return True

    def input_text(self, text: str) -> bool:
        print(f"[StaticImageController] input_text({text!r})")
        return True

    def scroll(self, dx: int, dy: int) -> bool:
        print(f"[StaticImageController] scroll({dx}, {dy})")
        return True

    def start_app(self, intent: str) -> bool:
        return True

    def stop_app(self, intent: str) -> bool:
        return True


def find_target_hwnd(class_regex: str, window_regex: str) -> tuple[int, str, str]:
    cls_pat = re.compile(class_regex)
    win_pat = re.compile(window_regex)
    windows = Toolkit.find_desktop_windows()
    for w in windows:
        if cls_pat.search(w.class_name) and win_pat.search(w.window_name):
            return w.hwnd, w.class_name, w.window_name
    raise RuntimeError(
        f"未找到目标窗口 (class_regex={class_regex!r}, window_regex={window_regex!r})。\n"
        "请先在 GUI 中点击「启动云游戏外壳」，或运行 scripts/launch_start_cloud.bat。"
    )


def _cdp_page_ready(port: int) -> bool:
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        raw = opener.open(f"http://127.0.0.1:{port}/json/list", timeout=1.5).read().decode("utf-8")
        targets = json.loads(raw)
        return any(t.get("type") == "page" and t.get("webSocketDebuggerUrl") for t in targets)
    except Exception:
        return False


def _launch_cloud_shell_process(env_name: str, debug_port: int | None = None) -> None:
    cmd = [
        sys.executable,
        "-X",
        "utf8",
        str(PROJECT_ROOT / "launch_cloud_shell.py"),
        "--env",
        env_name,
    ]
    if debug_port is not None:
        cmd.extend(["--debug-port", str(debug_port)])
    subprocess.Popen(
        cmd,
        cwd=str(PROJECT_ROOT),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _stop_requested(stop_flag_path: Path | None) -> bool:
    return stop_flag_path is not None and stop_flag_path.exists()


def create_controller(args: argparse.Namespace, stop_flag_path: Path | None = None):
    if args.test_image:
        ctrl = StaticImageController(Path(args.test_image).resolve())
        ctrl.set_screenshot_target_short_side(720)
        return ctrl

    ctrl_mode = args.controller or ("cdp" if args.env == "dev" else "cloud")
    should_auto_launch = (
        args.task in AUTO_LAUNCH_TASKS
        and not args.dry_run
        and not getattr(args, "no_auto_launch", False)
    )

    if ctrl_mode == "cdp":
        if not _cdp_page_ready(args.cdp_port) and should_auto_launch:
            print(f"[Runner][{args.env.upper()}] 未检测到 CDP 云游戏外壳 (127.0.0.1:{args.cdp_port})，正在自动启动 (1280x720)...")
            _launch_cloud_shell_process(args.env, debug_port=args.cdp_port)
            deadline = time.time() + 25.0
            while time.time() < deadline:
                if _stop_requested(stop_flag_path):
                    raise InterruptedError("收到优雅停止信号，已中止等待云游戏启动")
                if _cdp_page_ready(args.cdp_port):
                    break
                time.sleep(0.5)
            if _stop_requested(stop_flag_path):
                raise InterruptedError("收到优雅停止信号，已中止任务")
            time.sleep(3.0)
        print(f"[Runner][{args.env.upper()}] 使用 CDP 控制器连接 127.0.0.1:{args.cdp_port}")
        ctrl = CdpCloudController(host="127.0.0.1", port=args.cdp_port)
    elif ctrl_mode == "cloud":
        win_regex = r"^DeltaForce CloudShell \[DEV\]$" if args.env == "dev" else r"^DeltaForce CloudShell$"
        try:
            hwnd, cls, title = find_target_hwnd(r"^MaaEnd\.CloudShell$", win_regex)
        except RuntimeError:
            if not should_auto_launch:
                raise
            print(f"[Runner][{args.env.upper()}] 未检测到云游戏外壳窗口，正在自动启动 (1280x720)...")
            _launch_cloud_shell_process(args.env)
            hwnd = cls = title = None
            deadline = time.time() + 25.0
            while time.time() < deadline:
                if _stop_requested(stop_flag_path):
                    raise InterruptedError("收到优雅停止信号，已中止等待云游戏启动")
                try:
                    hwnd, cls, title = find_target_hwnd(r"^MaaEnd\.CloudShell$", win_regex)
                    break
                except RuntimeError:
                    time.sleep(0.5)
            if hwnd is None:
                raise RuntimeError("自动启动云游戏外壳超时，请检查 cloud-shell/maaend-cloud.exe 是否正常运行。")
            print(f"[Runner][{args.env.upper()}] 云游戏外壳已启动，等待页面加载...")
            for _ in range(6):
                if _stop_requested(stop_flag_path):
                    raise InterruptedError("收到优雅停止信号，已中止任务")
                time.sleep(0.5)
        print(f"[Runner][{args.env.upper()}] 已匹配云游戏外壳窗口: HWND={hwnd}, class={cls!r}, title={title!r}")
        ctrl = Win32Controller(
            hWnd=hwnd,
            screencap_method=MaaWin32ScreencapMethodEnum.PrintWindow,
            mouse_method=MaaWin32InputMethodEnum.PostMessage,
            keyboard_method=MaaWin32InputMethodEnum.PostMessage,
        )
    else:
        hwnd, cls, title = find_target_hwnd(r"^UnrealWindow$", r"三角洲行动")
        print(f"[Runner][{args.env.upper()}] 已匹配本地游戏窗口: HWND={hwnd}, class={cls!r}, title={title!r}")
        ctrl = Win32Controller(
            hWnd=hwnd,
            screencap_method=MaaWin32ScreencapMethodEnum.DXGI_DesktopDup_Window,
            mouse_method=MaaWin32InputMethodEnum.Seize,
            keyboard_method=MaaWin32InputMethodEnum.Seize,
        )

    ctrl.set_screenshot_target_short_side(720)
    return ctrl


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
            except Exception:
                pass
    parser = argparse.ArgumentParser(description="DeltaForceMaa (MaaFramework) 命令行运行器（支持 prod / dev 隔离）")
    parser.add_argument(
        "--env",
        choices=["prod", "dev"],
        default="prod",
        help="运行环境：prod=生产(Win32后台 + debug/prod), dev=开发(默认CDP 9229 + debug/dev + save_draw)",
    )
    parser.add_argument(
        "--controller",
        choices=["cloud", "cdp", "native"],
        default=None,
        help="控制器类型（留空则 prod 默认 cloud，dev 默认 cdp）",
    )
    parser.add_argument("--cdp-port", type=int, default=9229, help="CDP 调试端口 (默认: 9229)")
    parser.add_argument(
        "--task",
        default="BlackSiteAutoCraftEntry",
        help=(
            "要执行的 Pipeline 入口节点 (默认: BlackSiteAutoCraftEntry；"
            "可选 CloudStartEntry / EnterBlackSiteEntry / BlackSiteFetchProfitsEntry / "
            "BlackSiteProfitCraftEntry / BlackSiteProfitLoopEntry / BlackSiteCraftLoopEntry)"
        ),
    )
    parser.add_argument("--profit", action="store_true", help="开启联机每小时最高利润方案（自动拉取 moligod 实时行情）")
    parser.add_argument("--level", default="all", help="联机收益折算的制造台等级: all / 1 / 2 / 3 (默认: all)")
    parser.add_argument("--sync-user-config", action="store_true", help="配合 BlackSiteFetchProfitsEntry 将 Top1 同步写入 user_config.yaml")
    parser.add_argument("--dry-run", action="store_true", help="仅识别状态，不执行点击与制造")
    parser.add_argument("--loop", action="store_true", help="持续循环挂机模式（含后台保活）")
    parser.add_argument("--keepalive", type=int, default=180, help="云游戏保活间隔秒数 (默认: 180)")
    parser.add_argument("--no-auto-exit", action="store_true", help="循环等待期间不自动退出云游戏（保持在线保活）")
    parser.add_argument("--no-auto-launch", action="store_true", help="未检测到云游戏外壳时不自动拉起浏览器")
    parser.add_argument("--save-draw", action="store_true", help="强制开启 MaaFramework 识别可视化调试图")
    parser.add_argument("--no-save-draw", action="store_true", help="强制关闭识别可视化调试图")
    parser.add_argument("--test-image", default="", help="使用本地静态截图离线验证 Pipeline 与 OCR")
    parser.add_argument("--max-cost-ratio", type=float, default=None, help="覆盖一键补齐价格风控比例上限（如 1.25，0 表示关闭）")
    parser.add_argument("--min-net-profit", type=float, default=None, help="覆盖一键补齐溢价后的保底预估净利下限（哈夫币）")
    parser.add_argument("--stop-flag", default="", help="优雅停止信号文件路径（文件出现时自动触发 tasker.post_stop）")
    args = parser.parse_args()

    log_dir = PROJECT_ROOT / "debug" / args.env
    log_dir.mkdir(parents=True, exist_ok=True)

    Toolkit.init_option(str(PROJECT_ROOT))
    Tasker.set_log_dir(str(log_dir))
    save_draw = (args.env == "dev" or args.save_draw) and not args.no_save_draw
    Tasker.set_save_draw(save_draw)
    Tasker.set_save_on_error(True)

    resource = Resource()
    resource.register_custom_action("BlackSiteFetchProfitsAction", BlackSiteFetchProfitsAction())
    resource.register_custom_action("BlackSiteCraftOrchestrator", BlackSiteCraftOrchestrator())

    stop_flag_path = Path(args.stop_flag).resolve() if args.stop_flag else None

    print(f"[Runner][{args.env.upper()}] 日志目录: {log_dir} | save_draw={save_draw}")
    print(f"[Runner][{args.env.upper()}] 加载资源包: {RESOURCE_DIR}")
    if not resource.post_bundle(str(RESOURCE_DIR)).wait().succeeded:
        raise RuntimeError(f"加载资源包失败: {RESOURCE_DIR}")
    print(f"[Runner][{args.env.upper()}] 资源加载完成，已加载节点数: {len(resource.node_list)}")

    try:
        controller = create_controller(args, stop_flag_path=stop_flag_path)
    except InterruptedError as exc:
        print(f"[Runner][{args.env.upper()}] {exc}")
        if stop_flag_path is not None:
            stop_flag_path.unlink(missing_ok=True)
        return 0
    if not controller.post_connection().wait().succeeded:
        raise RuntimeError("控制器连接失败")

    tasker = Tasker()
    if not tasker.bind(resource, controller):
        raise RuntimeError("Tasker 绑定 Resource/Controller 失败")

    pipeline_override: dict[str, Any] = {}
    if args.task == "BlackSiteFetchProfitsEntry":
        pipeline_override[args.task] = {
            "custom_action_param": {
                "level": args.level,
                "top_n": 5,
                "min_hourly_profit": 0,
                "sync_user_config": bool(args.sync_user_config),
            }
        }
    elif args.task in (
        "BlackSiteAutoCraftEntry",
        "BlackSiteCraftLoopEntry",
        "BlackSiteProfitCraftEntry",
        "BlackSiteProfitLoopEntry",
    ):
        use_profit = bool(args.profit or args.task in ("BlackSiteProfitCraftEntry", "BlackSiteProfitLoopEntry"))
        is_loop = bool(args.loop or args.task in ("BlackSiteCraftLoopEntry", "BlackSiteProfitLoopEntry"))
        ctrl_mode = args.controller or ("cdp" if args.env == "dev" else "cloud")
        cap_param: dict[str, Any] = {
            "dry_run": bool(args.dry_run or bool(args.test_image)),
            "loop": is_loop and not args.dry_run and not args.test_image,
            "use_profit_plan": use_profit,
            "refresh_profit": use_profit,
            "profit_level": args.level,
            "profit_top_n": 5,
            "profit_min_hourly": 0,
            "keepalive_interval": int(args.keepalive),
        }
        if args.no_auto_exit or ctrl_mode == "native":
            cap_param["auto_exit_cloud_on_wait"] = False
        if args.max_cost_ratio is not None:
            cap_param["price_guard_max_cost_ratio"] = float(args.max_cost_ratio)
        if args.min_net_profit is not None:
            cap_param["price_guard_min_profit"] = float(args.min_net_profit)
        pipeline_override[args.task] = {"custom_action_param": cap_param}

    watcher_done = threading.Event()
    if stop_flag_path is not None:
        if stop_flag_path.exists():
            print(f"[Runner][{args.env.upper()}] 启动前已收到优雅停止信号，直接退出")
            stop_flag_path.unlink(missing_ok=True)
            return 0

        def _watch_stop_flag() -> None:
            while not watcher_done.is_set():
                if stop_flag_path.exists():
                    print(f"[Runner][{args.env.upper()}] 收到优雅停止信号，正在安全中止当前任务...")
                    try:
                        tasker.post_stop()
                    except Exception as exc:
                        print(f"[Runner][{args.env.upper()}] 触发 post_stop 失败: {exc}")
                    return
                watcher_done.wait(0.15)

        threading.Thread(target=_watch_stop_flag, name="StopFlagWatcher", daemon=True).start()

    print(f"[Runner][{args.env.upper()}] 开始执行任务: {args.task} (override={pipeline_override})")
    try:
        job = tasker.post_task(args.task, pipeline_override)
        detail = job.wait().get()
        print(f"[Runner][{args.env.upper()}] 任务结束: succeeded={job.succeeded}, task_id={getattr(detail, 'task_id', None)}")
        return 0 if job.succeeded else 1
    finally:
        watcher_done.set()
        if stop_flag_path is not None:
            try:
                stop_flag_path.unlink(missing_ok=True)
            except Exception:
                pass


if __name__ == "__main__":
    sys.exit(main())
