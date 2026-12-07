from __future__ import annotations

import argparse
import json
import py_compile
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def run_ci_checks() -> int:
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))
    # 1. Compile all Python source files
    py_files = [
        p
        for p in PROJECT_ROOT.rglob("*.py")
        if ".venv" not in p.parts and "release" not in p.parts and "build_cache" not in p.parts
    ]
    for f in py_files:
        py_compile.compile(str(f), doraise=True)
    print(f"[CI] py_compile passed ({len(py_files)} files)")

    # 2. Validate JSON pipelines & manifests
    pipeline_files = sorted((PROJECT_ROOT / "resource" / "pipeline").glob("*.json"))
    assert pipeline_files, "No pipeline JSON files found"
    for p in pipeline_files:
        data = json.loads(p.read_text(encoding="utf-8"))
        assert isinstance(data, dict) and data, f"Empty pipeline: {p}"
    for rel in (
        "interface.json",
        "resource/default_pipeline.json",
        "config/maa_option.json",
        "config/profit_exclude.json",
    ):
        json.loads((PROJECT_ROOT / rel).read_text(encoding="utf-8"))
    print(f"[CI] JSON validation passed ({len(pipeline_files)} pipelines + 4 manifests)")

    # 3. Validate YAML configs & core helpers
    from agent.craft_service import (
        best_match_item,
        load_static_config,
        load_user_config,
        parse_remain_seconds,
    )
    from agent.profit_service import clean_recipe_name
    from gui.log_formatter import format_log_entry

    cfg = load_static_config()
    ucfg = load_user_config()
    assert set(cfg["departments"].keys()) == {"tech", "work", "medical", "armor"}
    assert "auto_exit_cloud_on_wait" in ucfg

    assert clean_recipe_name(".45 ACP Super\u200b") == ".45 ACP Super"
    assert best_match_item(".45 ACP Super", [".45 ACP Super\u200b"])[1] == 100.0
    assert parse_remain_seconds("07:59:44") == 7 * 3600 + 59 * 60 + 44

    e1 = format_log_entry("[Runner][PROD] 日志目录: foo | save_draw=False")
    assert e1.user_text is None
    e2 = format_log_entry("  - 工作台(work   ): Top1=.45 ACP Super (+31,424/h, 净利+251,396, 耗时8h)")
    assert "+31,424/h" in (e2.user_text or "")

    # 4. Run unit test suite under tests/
    tests_dir = PROJECT_ROOT / "tests"
    if tests_dir.is_dir():
        suite = unittest.defaultTestLoader.discover(str(tests_dir), pattern="test_*.py")
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        assert result.wasSuccessful(), f"Unit tests failed: {len(result.failures)} failures, {len(result.errors)} errors"
        print(f"[CI] unittest passed ({result.testsRun} tests)")

    print("[CI] ALL_CI_CHECKS_PASSED")
    return 0


def run_portable_smoke(portable_dir: Path) -> int:
    root = portable_dir.resolve()
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    bat_files = list(root.rglob("*.bat"))
    assert not bat_files, f"Unexpected .bat files in portable release: {bat_files}"
    assert (root / "DeltaForceMaa.exe").is_file(), "Missing DeltaForceMaa.exe"
    assert (root / "config" / "release_mode.json").is_file(), "Missing config/release_mode.json"
    assert not (root / "cloud-shell" / "cache").exists(), "Unexpected cloud-shell/cache in release"

    import cv2  # noqa: F401
    import numpy  # noqa: F401
    import qfluentwidgets  # noqa: F401
    import rapidfuzz  # noqa: F401
    import websocket  # noqa: F401
    import win32gui  # noqa: F401
    import yaml  # noqa: F401
    from maa.resource import Resource
    from maa.toolkit import Toolkit

    from gui.state import load_release_info

    is_rel, ver = load_release_info()
    assert is_rel is True, f"Expected release mode=True, got {is_rel}"

    Toolkit.init_option(str(root))
    res = Resource()
    assert res.post_bundle(str(root / "resource")).wait().succeeded, "Failed to load resource bundle"
    print(f"[PortableSmoke] OK: nodes={len(res.node_list)}, release_ver={ver}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="MaaDeltaForce CI & Portable Release Verifier")
    parser.add_argument("--mode", choices=["ci", "portable"], default="ci")
    parser.add_argument("--portable-dir", default="", help="Path to built portable folder (for --mode portable)")
    args = parser.parse_args()

    if args.mode == "portable":
        target = Path(args.portable_dir) if args.portable_dir else PROJECT_ROOT
        return run_portable_smoke(target)
    return run_ci_checks()


if __name__ == "__main__":
    sys.exit(main())
