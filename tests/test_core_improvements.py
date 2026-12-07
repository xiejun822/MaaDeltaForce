from __future__ import annotations

import ctypes
from ctypes import wintypes
import gzip
import hashlib
import json
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
import zipfile

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from agent.craft_service import (
    atomic_dump_yaml,
    atomic_write_json,
    atomic_write_text,
    best_match_item,
    consume_queue_item,
    evaluate_buy_price_guard,
    parse_price,
    parse_remain_seconds,
)
from agent.feedback import build_feedback_bundle, sanitize_text
from agent.profit_service import add_persisted_exclude, clean_recipe_name, load_persisted_excludes
from agent.updater import (
    ReleaseAsset,
    UpdateInfo,
    download_asset,
    extract_zip_to_staging,
    fetch_checksums,
    is_newer_version,
    is_protected_relative_path,
    parse_sha256sums,
    prepare_and_download_update,
    safe_extract_zip,
)
import fetch_crafting_profits as fcp
from gui.log_formatter import format_log_entry


def _encrypt_aes_gcm_win(key: bytes, iv: bytes, plaintext: bytes, aad: bytes) -> bytes:
    """使用 Windows 原生 bcrypt.dll 加密 AES-256-GCM 测试载荷，用于闭环验证 fetch_crafting_profits 解密链路。"""
    bcrypt = ctypes.WinDLL("bcrypt.dll")
    ntstatus = ctypes.c_long
    handle_ptr = ctypes.POINTER(wintypes.HANDLE)

    bcrypt.BCryptOpenAlgorithmProvider.argtypes = [handle_ptr, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.ULONG]
    bcrypt.BCryptOpenAlgorithmProvider.restype = ntstatus
    bcrypt.BCryptSetProperty.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR, ctypes.c_void_p, wintypes.ULONG, wintypes.ULONG]
    bcrypt.BCryptSetProperty.restype = ntstatus
    bcrypt.BCryptGenerateSymmetricKey.argtypes = [
        wintypes.HANDLE, handle_ptr, ctypes.c_void_p, wintypes.ULONG, ctypes.c_void_p, wintypes.ULONG, wintypes.ULONG
    ]
    bcrypt.BCryptGenerateSymmetricKey.restype = ntstatus
    bcrypt.BCryptEncrypt.argtypes = [
        wintypes.HANDLE, ctypes.c_void_p, wintypes.ULONG, ctypes.c_void_p, ctypes.c_void_p,
        wintypes.ULONG, ctypes.c_void_p, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG), wintypes.ULONG
    ]
    bcrypt.BCryptEncrypt.restype = ntstatus
    bcrypt.BCryptDestroyKey.argtypes = [wintypes.HANDLE]
    bcrypt.BCryptDestroyKey.restype = ntstatus
    bcrypt.BCryptCloseAlgorithmProvider.argtypes = [wintypes.HANDLE, wintypes.ULONG]
    bcrypt.BCryptCloseAlgorithmProvider.restype = ntstatus

    h_alg = wintypes.HANDLE()
    h_key = wintypes.HANDLE()
    try:
        assert bcrypt.BCryptOpenAlgorithmProvider(ctypes.byref(h_alg), "AES", None, 0) == 0
        mode = ctypes.create_unicode_buffer("ChainingModeGCM")
        assert bcrypt.BCryptSetProperty(h_alg, "ChainingMode", mode, ctypes.sizeof(mode), 0) == 0
        key_buf = ctypes.create_string_buffer(key, len(key))
        assert bcrypt.BCryptGenerateSymmetricKey(h_alg, ctypes.byref(h_key), None, 0, key_buf, len(key), 0) == 0

        iv_buf = ctypes.create_string_buffer(iv, len(iv))
        aad_buf = ctypes.create_string_buffer(aad, len(aad))
        tag_buf = ctypes.create_string_buffer(fcp.GCM_TAG_LEN)
        pt_buf = ctypes.create_string_buffer(plaintext, len(plaintext))
        ct_buf = ctypes.create_string_buffer(max(len(plaintext), 1))

        auth_info = fcp._BCRYPT_AUTHENTICATED_CIPHER_MODE_INFO()
        auth_info.cbSize = ctypes.sizeof(auth_info)
        auth_info.dwInfoVersion = 1
        auth_info.pbNonce = ctypes.addressof(iv_buf)
        auth_info.cbNonce = len(iv)
        auth_info.pbAuthData = ctypes.addressof(aad_buf)
        auth_info.cbAuthData = len(aad)
        auth_info.pbTag = ctypes.addressof(tag_buf)
        auth_info.cbTag = fcp.GCM_TAG_LEN

        out_len = wintypes.ULONG(0)
        st = bcrypt.BCryptEncrypt(
            h_key, pt_buf, len(plaintext), ctypes.byref(auth_info),
            None, 0, ct_buf, len(plaintext), ctypes.byref(out_len), 0
        )
        assert st == 0, f"BCryptEncrypt failed: 0x{st & 0xFFFFFFFF:08X}"
        return ct_buf.raw[: out_len.value] + tag_buf.raw[: fcp.GCM_TAG_LEN]
    finally:
        if h_key:
            bcrypt.BCryptDestroyKey(h_key)
        if h_alg:
            bcrypt.BCryptCloseAlgorithmProvider(h_alg, 0)


class TestPriceGuardAndCraftHelpers(unittest.TestCase):
    def test_price_guard_rejects_invalid_or_non_positive(self) -> None:
        ok, reason = evaluate_buy_price_guard(None, estimated_cost=100_000)
        self.assertFalse(ok)
        self.assertIn("price=None", reason)

        ok, _ = evaluate_buy_price_guard(0, estimated_cost=100_000)
        self.assertFalse(ok)

    def test_price_guard_allows_below_or_within_tolerance(self) -> None:
        # 已有部分材料，实测补齐价低于估算总成本 -> 放行
        ok, _ = evaluate_buy_price_guard(45_000, estimated_cost=100_000, estimated_profit=20_000, max_cost_ratio=1.25)
        self.assertTrue(ok)

        # 小幅涨价 10% 且折算净利仍为正 -> 放行
        ok, _ = evaluate_buy_price_guard(110_000, estimated_cost=100_000, estimated_profit=25_000, max_cost_ratio=1.25)
        self.assertTrue(ok)

    def test_price_guard_blocks_ratio_surge(self) -> None:
        # 涨价 40% 超过 1.25 倍上限 -> 熔断
        ok, reason = evaluate_buy_price_guard(140_000, estimated_cost=100_000, estimated_profit=80_000, max_cost_ratio=1.25)
        self.assertFalse(ok)
        self.assertIn("超过估算成本上限", reason)

    def test_price_guard_blocks_profit_erosion(self) -> None:
        # 虽然只溢价 15%（< 25%），但原本净利只有 10,000，溢价 15,000 已亏损 -> 熔断
        ok, reason = evaluate_buy_price_guard(
            115_000,
            estimated_cost=100_000,
            estimated_profit=10_000,
            max_cost_ratio=1.25,
            min_net_profit=0.0,
        )
        self.assertFalse(ok)
        self.assertIn("跌破下限", reason)

    def test_price_guard_static_queue_and_disabled_ratio(self) -> None:
        # 静态队列无估算成本 -> 只要价格合法即放行
        ok, _ = evaluate_buy_price_guard(999_999, estimated_cost=None, estimated_profit=None)
        self.assertTrue(ok)

        # 关闭比例熔断 (0) 且无净利约束 -> 放行
        ok, _ = evaluate_buy_price_guard(200_000, estimated_cost=100_000, estimated_profit=None, max_cost_ratio=0)
        self.assertTrue(ok)

    def test_parsers_and_fuzzy_match(self) -> None:
        self.assertEqual(parse_price("123,456"), 123456)
        self.assertIsNone(parse_price("无价格"))
        self.assertEqual(parse_remain_seconds("07:59:44"), 7 * 3600 + 59 * 60 + 44)
        self.assertEqual(clean_recipe_name(".45 ACP Super\u200b（全新）"), ".45 ACP Super")
        self.assertEqual(best_match_item(".45 ACP Super", [".45 ACP Super\u200b"])[1], 100.0)


class TestAtomicWritesAndConfigs(unittest.TestCase):
    def test_atomic_write_text_and_json(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "nested" / "state.json"
            atomic_write_json(target, {"hello": "三角洲", "n": 42})
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"hello": "三角洲", "n": 42})
            # 确认不残留 .tmp 文件
            leftovers = list(target.parent.glob("*.tmp"))
            self.assertEqual(leftovers, [])

            atomic_write_text(target, "updated")
            self.assertEqual(target.read_text(encoding="utf-8"), "updated")

    def test_consume_queue_item_preserves_comments_and_decrements(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "user_config.yaml"
            cfg.write_text(
                "# 保留注释\n"
                "tech:\n"
                "  - [测试配件A, 2]\n"
                "  - [测试配件B, -1]\n"
                "work:\n"
                "  - [9x39mm BP, 1]\n",
                encoding="utf-8",
            )
            consume_queue_item("tech", path=cfg)
            txt1 = cfg.read_text(encoding="utf-8")
            self.assertIn("# 保留注释", txt1)
            self.assertIn("[测试配件A, 1]", txt1)

            consume_queue_item("work", path=cfg)
            txt2 = cfg.read_text(encoding="utf-8")
            self.assertNotIn("9x39mm BP", txt2)

    def test_add_persisted_exclude_atomic(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "profit_exclude.json"
            add_persisted_exclude("测试道具（全新）", dep="tech", reason="未解锁", path=p)
            items = load_persisted_excludes(p)
            self.assertIn("测试道具", items)
            self.assertEqual(items["测试道具"]["dep"], "tech")


class TestUpdaterSecurity(unittest.TestCase):
    def test_safe_extract_zip_blocks_zip_slip_variants(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            for idx, bad_name in enumerate(("../evil.txt", "sub/../../escape.dll", "/abs/path.txt", "C:/win.txt")):
                zp = base / f"bad_{idx}.zip"
                with zipfile.ZipFile(zp, "w") as zf:
                    zf.writestr(bad_name, "pwned")
                with self.assertRaises(ValueError, msg=f"Should reject {bad_name}"):
                    safe_extract_zip(zp, base / f"out_{idx}")

    def test_safe_extract_zip_blocks_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            zp = base / "symlink.zip"
            info = zipfile.ZipInfo("link_name")
            info.create_system = 3  # Unix
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            with zipfile.ZipFile(zp, "w") as zf:
                zf.writestr(info, "/etc/passwd")
            with self.assertRaises(ValueError):
                safe_extract_zip(zp, base / "out")

    def test_extract_zip_to_staging_valid_and_unwraps_top_dir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            zp = base / "good.zip"
            with zipfile.ZipFile(zp, "w") as zf:
                zf.writestr("DeltaForceMaa-v1.0.3-win64-portable/gui_app.py", "print('ok')")
                zf.writestr("DeltaForceMaa-v1.0.3-win64-portable/config/release_mode.json", '{"release":true}')
            root = extract_zip_to_staging(zp, base / "stage")
            self.assertTrue((root / "gui_app.py").is_file())
            self.assertTrue((root / "config" / "release_mode.json").is_file())

    def test_download_and_prepare_require_sha256_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            asset = ReleaseAsset(name="DeltaForceMaa-v1.0.3-app-update.zip", url="https://example.com/a.zip", size=100)
            with self.assertRaises(RuntimeError) as ctx:
                download_asset(asset, Path(td) / "a.zip", expected_sha256="")
            self.assertIn("SHA-256", str(ctx.exception))

            info = UpdateInfo(
                current_version="1.0.2",
                latest_version="1.0.3",
                tag_name="v1.0.3",
                release_name="v1.0.3",
                release_notes="",
                html_url="https://github.com/quensol/MaaDeltaForce/releases/tag/v1.0.3",
                published_at="",
                install_mode="portable",
                is_update_available=True,
                preferred_asset=asset,
                fallback_portable_asset=None,
                checksum_asset=None,
                package_kind="app_update",
            )
            with self.assertRaises(RuntimeError) as ctx2:
                prepare_and_download_update(info, app_root=Path(td))
            self.assertIn("SHA-256", str(ctx2.exception))

    def test_fetch_checksums_detects_conflicting_mirrors(self) -> None:
        asset = ReleaseAsset(
            name="SHA256SUMS.txt",
            url="https://github.com/quensol/MaaDeltaForce/releases/download/v1.0.3/SHA256SUMS.txt",
        )
        h1 = "a" * 64
        h2 = "b" * 64

        def fake_get(url: str, *, timeout: float = 12.0, accept: str = "*/*", proxy_url: str | None = None) -> bytes:
            if url == asset.url:
                raise OSError("direct blocked")
            if "ghfast.top" in url:
                return f"{h1}  DeltaForceMaa-v1.0.3-app-update.zip\n".encode("utf-8")
            if "gh-proxy.com" in url:
                return f"{h2}  DeltaForceMaa-v1.0.3-app-update.zip\n".encode("utf-8")
            raise OSError("other blocked")

        with mock.patch("agent.updater._http_get_bytes", side_effect=fake_get):
            with self.assertRaises(RuntimeError) as ctx:
                fetch_checksums(asset, mirror_mode="auto", proxy_url="")
            self.assertIn("不一致", str(ctx.exception))

    def test_version_checksum_and_protected_paths(self) -> None:
        self.assertTrue(is_newer_version("1.0.3", "1.0.2"))
        self.assertFalse(is_newer_version("1.0.2", "1.0.2"))
        self.assertTrue(is_protected_relative_path("cloud-shell\\cache\\start-qq\\Cookies"))
        self.assertTrue(is_protected_relative_path("user_config.yaml"))
        self.assertFalse(is_protected_relative_path("agent/actions.py"))
        parsed = parse_sha256sums(f"{'0' * 64}  foo.zip\n{'f' * 64} *bar.exe\n")
        self.assertEqual(parsed["foo.zip"], "0" * 64)
        self.assertEqual(parsed["bar.exe"], "f" * 64)


class TestFeedbackSanitization(unittest.TestCase):
    def test_sanitize_text_redacts_sensitive_fields(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "AppRoot"
            root.mkdir()
            sample = (
                f"Path={root}\\config\\user.yaml\n"
                "Home=C:\\Users\\Alice\\Desktop\\test.log\n"
                "Posix=D:/Users/Bob/file.txt\n"
                "CNUID: 123456789_01\n"
                "[世界] 玩家A: 组队来人\n"
                "notify_webhook_url: https://custom.internal/secret-hook-123\n"
                "Hook=https://open.feishu.cn/open-apis/bot/v2/hook/abc-def-123\n"
                "URL=https://example.com/api?token=supersecret&foo=bar\n"
                "Mail=alice@example.com\n"
            )
            cleaned = sanitize_text(sample, app_root=root)
            self.assertNotIn("Alice", cleaned)
            self.assertNotIn("Bob", cleaned)
            self.assertNotIn("123456789_01", cleaned)
            self.assertNotIn("玩家A", cleaned)
            self.assertNotIn("secret-hook-123", cleaned)
            self.assertNotIn("abc-def-123", cleaned)
            self.assertNotIn("supersecret", cleaned)
            self.assertNotIn("alice@example.com", cleaned)
            self.assertIn("<APP_DIR>", cleaned)
            self.assertIn("CNUID:<REDACTED>", cleaned)

    def test_feedback_bundle_excludes_cache_and_screenshots(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "cloud-shell" / "cache").mkdir(parents=True)
            (root / "cloud-shell" / "cache" / "Cookies").write_text("SECRET_COOKIE", encoding="utf-8")
            (root / "captures").mkdir()
            (root / "captures" / "latest.png").write_bytes(b"\x89PNGFAKE")
            (root / "user_config.yaml").write_text(
                'notify_webhook_url: "https://oapi.dingtalk.com/robot/send?access_token=topsecret"\n',
                encoding="utf-8",
            )
            bundle = build_feedback_bundle(
                category="bug",
                title="Test",
                description="Details",
                gui_log_lines=["CNUID:999888"],
                include_maafw_log=False,
                output_path=root / "out.zip",
                app_root=root,
            )
            with zipfile.ZipFile(bundle.zip_path, "r") as zf:
                names = zf.namelist()
                self.assertFalse(any("cache" in n or n.endswith(".png") for n in names))
                ucfg_txt = zf.read("configs/user_config.yaml").decode("utf-8")
                self.assertNotIn("topsecret", ucfg_txt)
                gui_txt = zf.read("gui_log_sanitized.txt").decode("utf-8")
                self.assertNotIn("999888", gui_txt)


class TestProfitSnapshotAndFormatter(unittest.TestCase):
    def test_snapshot_decrypt_and_recommend(self) -> None:
        sample_snapshot = {
            "generated_at": 1765000000000,
            "recipes": [
                {
                    "id": 1,
                    "place": "workbench",
                    "required_level": 2,
                    "output_display_name": "9x39mm BP",
                    "estimated_material_cost": 50000,
                    "estimated_profit": 120000,
                    "missing_price_count": 0,
                    "durations_by_level": {
                        "2": {"duration_seconds": 14400},
                        "3": {"duration_seconds": 10800},
                    },
                },
                {
                    "id": 2,
                    "place": "workbench",
                    "required_level": 3,
                    "output_display_name": "7.62x51mm M61",
                    "estimated_material_cost": 100000,
                    "estimated_profit": 300000,
                    "missing_price_count": 0,
                    "durations_by_level": {
                        "3": {"duration_seconds": 28800},
                    },
                },
            ],
        }
        if sys.platform == "win32":
            wire_key = "unit-test-wire-key-2026"
            aes_key = hashlib.sha256(wire_key.encode("utf-8")).digest()
            iv = b"0123456789ab"
            compressed = gzip.compress(json.dumps(sample_snapshot).encode("utf-8"))
            ct_and_tag = _encrypt_aes_gcm_win(aes_key, iv, compressed, fcp.SNAPSHOT_AAD)
            raw = bytes([fcp.SNAPSHOT_VERSION]) + iv + ct_and_tag
            decoded = fcp.decode_snapshot_payload(raw, wire_key)
            self.assertEqual(decoded["generated_at"], 1765000000000)
            self.assertEqual(len(decoded["recipes"]), 2)
        else:
            decoded = sample_snapshot

        rec_all = fcp.recommend_best_per_place(decoded, level="all", sort_by="profit_per_hour")
        self.assertEqual(rec_all["workbench"][0]["output_display_name"], "9x39mm BP")
        self.assertAlmostEqual(rec_all["workbench"][0]["profit_per_hour"], 40000.0)

        rec_lv2 = fcp.recommend_best_per_place(decoded, level=2, sort_by="profit_per_hour")
        self.assertEqual(len(rec_lv2["workbench"]), 1)
        self.assertAlmostEqual(rec_lv2["workbench"][0]["profit_per_hour"], 30000.0)

    def test_log_formatter_price_guard(self) -> None:
        entry = format_log_entry(
            "[MaaCraft] ⚠️ 触发价格风控熔断，放弃 9x39mm BP (补齐总价 180,000 超过估算成本上限 125,000)，按 Esc 顺延候选"
        )
        self.assertEqual(entry.level, "warning")
        self.assertIsNotNone(entry.user_text)
        self.assertIn("价格风控熔断", entry.user_text or "")
        self.assertIn("9x39mm BP", entry.user_text or "")


class TestEndToEndOrchestratorAndRollback(unittest.TestCase):
    def test_atomic_dump_yaml_preserves_original_on_serialization_error(self) -> None:
        from ruamel.yaml import YAML

        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "user_config.yaml"
            target.write_text("tech:\n  - [原始物品, -1]\n", encoding="utf-8")
            ryaml = YAML()
            # 传入无法被 YAML 序列化的自定义对象，确保原文件完好且无残留 .tmp 文件
            with self.assertRaises(Exception):
                atomic_dump_yaml(ryaml, {"bad": object()}, target)
            self.assertEqual(target.read_text(encoding="utf-8"), "tech:\n  - [原始物品, -1]\n")
            self.assertEqual(list(Path(td).glob("*.tmp")), [])

    def test_portable_update_script_contains_backup_and_rollback(self) -> None:
        from agent.updater import launch_portable_update_script

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            extracted = base / "extracted"
            app_root = base / "app"
            extracted.mkdir()
            app_root.mkdir()
            with mock.patch("agent.updater.subprocess.Popen") as popen_mock:
                script_path = launch_portable_update_script(
                    extracted,
                    app_root=app_root,
                    wait_pid=999999,
                    relaunch_after=False,
                )
                popen_mock.assert_called_once()
                body = script_path.read_text(encoding="utf-8-sig")
                self.assertIn("$BackupDir", body)
                self.assertIn("rolling back", body)
                self.assertIn("Test-Protected", body)

    def test_orchestrator_price_guard_aborts_surge_and_allows_normal(self) -> None:
        """
        端到端验证 BlackSiteCraftOrchestrator._execute_selected_item_craft：
        - 市场飙价时按 Esc 放弃、不点购买、不写入永久排除表；
        - 价格正常时正常点击购买并点击生产。
        """
        import types

        # 若在未安装 maafw/cv2 的轻量 CI 环境，临时注入轻量 stub 让编排器可导入并运行状态机测试
        injected_mods: list[str] = []
        if "maa" not in sys.modules:
            try:
                import maa.context  # noqa: F401
            except ImportError:
                maa_pkg = types.ModuleType("maa")
                ctx_mod = types.ModuleType("maa.context")
                ctx_mod.Context = object  # type: ignore[attr-defined]
                ca_mod = types.ModuleType("maa.custom_action")

                class _DummyCustomAction:
                    class RunArg:
                        custom_action_param = ""

                    class RunResult:
                        def __init__(self, success: bool = True) -> None:
                            self.success = success

                ca_mod.CustomAction = _DummyCustomAction  # type: ignore[attr-defined]
                for name, mod in (("maa", maa_pkg), ("maa.context", ctx_mod), ("maa.custom_action", ca_mod)):
                    sys.modules[name] = mod
                    injected_mods.append(name)

        if "cv2" not in sys.modules:
            try:
                import cv2  # noqa: F401
            except ImportError:
                sys.modules["cv2"] = types.ModuleType("cv2")
                injected_mods.append("cv2")
        if "numpy" not in sys.modules:
            try:
                import numpy  # noqa: F401
            except ImportError:
                np_mod = types.ModuleType("numpy")
                np_mod.ndarray = object  # type: ignore[attr-defined]
                sys.modules["numpy"] = np_mod
                injected_mods.append("numpy")

        try:
            from agent.actions import BlackSiteCraftOrchestrator

            class _Reco:
                def __init__(self, hit: bool, text: str = "", box: tuple[int, int, int, int] | None = None) -> None:
                    self.hit = hit
                    self.best_result = types.SimpleNamespace(text=text, box=box) if hit or text else None
                    self.all_results = [self.best_result] if self.best_result else []

            class _FakeContext:
                def __init__(self, modal_price_text: str) -> None:
                    self.tasker = types.SimpleNamespace(stopping=False)
                    self.actions: list[tuple[str, dict | None]] = []
                    self._modal_price_text = modal_price_text
                    self._bought = False

                def run_action(self, name: str, pipeline_override: dict | None = None) -> None:
                    self.actions.append((name, pipeline_override))
                    if name == "BlackSiteClickAt" and pipeline_override:
                        xy = pipeline_override["BlackSiteClickAt"]["target"]
                        if xy == [640, 502]:
                            self._bought = True

                def run_recognition(self, name: str, _img: object, pipeline_override: dict | None = None) -> _Reco:
                    if name == "BlackSiteReadActionButton":
                        return _Reco(True, "开始生产" if self._bought else "一键补齐", (1050, 610, 140, 44))
                    if name == "BlackSiteReadActionHint":
                        return _Reco(False)
                    if name == "BlackSiteBuyModalTitle":
                        return _Reco(not self._bought, "一键补齐清单")
                    if name == "BlackSiteScanPrice":
                        return _Reco(True, self._modal_price_text, (590, 480, 100, 44))
                    return _Reco(False)

            orch = BlackSiteCraftOrchestrator()
            orch._grab_image = lambda _ctx: object()  # type: ignore[method-assign]

            # 场景 1：飙价 180,000（估算成本 100,000 × 1.25 = 125,000）-> 触发熔断按 Esc、不点购买、不写永久排除表
            ctx_surge = _FakeContext("180,000")
            with mock.patch("agent.actions.add_persisted_exclude") as exc_mock:
                ok_surge = orch._execute_selected_item_craft(
                    ctx_surge,
                    "work",
                    "9x39mm BP",
                    consume_config=False,
                    price_meta={"estimated_material_cost": 100000, "estimated_profit": 30000},
                    price_guard_max_ratio=1.25,
                    price_guard_min_profit=0.0,
                )
            self.assertFalse(ok_surge)
            exc_mock.assert_not_called()
            action_names = [a[0] for a in ctx_surge.actions]
            self.assertIn("BlackSitePressEsc", action_names)
            self.assertFalse(ctx_surge._bought)

            # 场景 2：正常价格 95,000 -> 放行购买并点击开始生产
            ctx_ok = _FakeContext("95,000")
            ok_normal = orch._execute_selected_item_craft(
                ctx_ok,
                "work",
                "9x39mm BP",
                consume_config=False,
                price_meta={"estimated_material_cost": 100000, "estimated_profit": 30000},
                price_guard_max_ratio=1.25,
                price_guard_min_profit=0.0,
            )
            self.assertTrue(ok_normal)
            self.assertTrue(ctx_ok._bought)
        finally:
            for name in injected_mods:
                sys.modules.pop(name, None)


if __name__ == "__main__":
    unittest.main()
