"""CLI --build-only 行为测试：构建索引后退出，不启动 stdio 服务。"""

import subprocess
import sys
from pathlib import Path

import yaml

from verilog_mcp_server.database.index_store import IndexStore


def _run(args, cwd):
    return subprocess.run(
        [sys.executable, "-m", "verilog_mcp_server", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_build_only_exits_without_starting_stdio(tmp_path):
    repo_root = Path(__file__).resolve().parents[1]
    rtl = tmp_path / "rtl"
    rtl.mkdir()
    (rtl / "top.v").write_text(
        "module top(input clk, output q);\n"
        "  assign q = clk;\n"
        "endmodule\n"
    )

    cache_path = tmp_path / "cache.db"
    cfg_path = tmp_path / "cfg.yaml"
    cfg_path.write_text(yaml.safe_dump({
        "index": {
            "paths": [str(rtl)],
            "extensions": [".v"],
            "exclude_dirs": [],
            "exclude_files": [],
        },
        "pyslang": {"enabled": False},
        "cache": {
            "path": str(cache_path),
            "auto_load": True,
            "auto_save": True,
        },
    }))

    proc = _run(["--build-only", "-c", str(cfg_path)], repo_root)
    output = proc.stdout + proc.stderr

    assert proc.returncode == 0, output
    assert "启动 Verilog MCP 服务器" not in output
    assert cache_path.exists()

    store = IndexStore(db_path=str(cache_path))
    assert store.has_module("top")


def test_help_lists_build_only(tmp_path):
    repo_root = Path(__file__).resolve().parents[1]
    proc = _run(["--help"], repo_root)
    assert proc.returncode == 0
    assert "--build-only" in proc.stdout
