"""filelist 相对路径基准与常见语法兼容测试"""
from __future__ import annotations

import logging
import os
from pathlib import Path

from verilog_mcp_server.database.index_store import IndexStore
from verilog_mcp_server.indexer.builder import IndexBuilder
from verilog_mcp_server.indexer.filelist_parser import FilelistParser
from verilog_mcp_server.indexer.project_scanner import ProjectScanner


def _mk(path: Path, text: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


class TestPathResolution:
    def test_top_level_filelist_in_subdir_uses_project_root(self, tmp_path):
        _mk(tmp_path / "rtl/a.sv", "module a; endmodule\n")
        fl = _mk(tmp_path / "filelist/project.f", "rtl/a.sv\n")

        result = FilelistParser().parse(str(fl), base_dir=str(tmp_path))

        assert result["files"] == [str(tmp_path / "rtl/a.sv")]

    def test_nested_f_inherits_project_root(self, tmp_path):
        _mk(tmp_path / "rtl/a.sv", "module a; endmodule\n")
        _mk(tmp_path / "filelist/rtl.f", "rtl/a.sv\n")
        fl = _mk(tmp_path / "filelist/project.f", "-f rtl.f\n")

        result = FilelistParser().parse(str(fl), base_dir=str(tmp_path))

        assert result["files"] == [str(tmp_path / "rtl/a.sv")]

    def test_dash_F_uses_sub_filelist_dir(self, tmp_path):
        _mk(tmp_path / "filelist/sub/a.sv", "module a; endmodule\n")
        _mk(tmp_path / "filelist/sub/sub.f", "a.sv\n")
        fl = _mk(tmp_path / "filelist/project.f", "-F sub/sub.f\n")

        result = FilelistParser().parse(str(fl), base_dir=str(tmp_path))

        assert result["files"] == [str(tmp_path / "filelist/sub/a.sv")]

    def test_filelist_dir_layout_still_supported(self, tmp_path):
        _mk(tmp_path / "rtl/a.sv", "module a; endmodule\n")
        fl = _mk(tmp_path / "project.f", "rtl/a.sv\n")

        # 不传 base_dir 时工程根为 cwd，候选均不存在时回退 filelist 目录
        result = FilelistParser().parse(str(fl))

        assert result["files"] == [os.path.normpath(str(tmp_path / "rtl/a.sv"))]

    def test_scanner_accepts_filelist_base_dir(self, tmp_path):
        _mk(tmp_path / "rtl/a.sv", "module a; endmodule\n")
        fl = _mk(tmp_path / "filelist/project.f", "rtl/a.sv\n")
        scanner = ProjectScanner({
            "paths": [str(fl)],
            "filelist_base_dir": str(tmp_path),
        })

        files, _, _ = scanner.scan()

        assert files == [Path(tmp_path / "rtl/a.sv")]


class TestSyntaxCompat:
    def test_incdir_multiple_dirs(self, tmp_path):
        (tmp_path / "inc1").mkdir()
        (tmp_path / "inc2").mkdir()
        fl = _mk(tmp_path / "project.f", "+incdir+inc1+inc2\n")

        result = FilelistParser().parse(str(fl), base_dir=str(tmp_path))

        assert result["incdirs"] == [
            str(tmp_path / "inc1"), str(tmp_path / "inc2")]

    def test_multiple_files_per_line(self, tmp_path):
        for name in ("a.sv", "b.sv", "c.sv"):
            _mk(tmp_path / "rtl" / name, "module m; endmodule\n")
        fl = _mk(tmp_path / "project.f", "rtl/a.sv rtl/b.sv rtl/c.sv\n")

        result = FilelistParser().parse(str(fl), base_dir=str(tmp_path))

        assert [Path(p).name for p in result["files"]] == ["a.sv", "b.sv", "c.sv"]

    def test_quoted_path_with_spaces(self, tmp_path):
        _mk(tmp_path / "rtl dir/x.sv", "module x; endmodule\n")
        fl = _mk(tmp_path / "project.f", '"rtl dir/x.sv"\n')

        result = FilelistParser().parse(str(fl), base_dir=str(tmp_path))

        assert result["files"] == [str(tmp_path / "rtl dir/x.sv")]

    def test_env_var_expansion(self, tmp_path, monkeypatch):
        _mk(tmp_path / "rtl/a.sv", "module a; endmodule\n")
        monkeypatch.setenv("RTL_ROOT", str(tmp_path / "rtl"))
        fl = _mk(tmp_path / "project.f", "$RTL_ROOT/a.sv\n")

        result = FilelistParser().parse(str(fl), base_dir=str(tmp_path))

        assert result["files"] == [str(tmp_path / "rtl/a.sv")]

    def test_inline_hash_comment(self, tmp_path):
        _mk(tmp_path / "rtl/a.sv", "module a; endmodule\n")
        fl = _mk(tmp_path / "project.f", "rtl/a.sv # trailing comment\n")

        result = FilelistParser().parse(str(fl), base_dir=str(tmp_path))

        assert result["files"] == [str(tmp_path / "rtl/a.sv")]

    def test_multiple_defines_per_line(self, tmp_path):
        fl = _mk(tmp_path / "project.f", "+define+A +define+B=2\n")

        result = FilelistParser().parse(str(fl), base_dir=str(tmp_path))

        assert result["defines"] == {"A": "", "B": "2"}


class TestBuildWithFilelist:
    @staticmethod
    def _config(root: Path, fl: Path) -> dict:
        return {
            "index": {
                "paths": [str(fl)],
                "filelist_base_dir": str(root),
                "extensions": [".v", ".sv", ".svh"],
                "exclude_dirs": [],
                "exclude_files": [],
            },
            "pyslang": {"enabled": False},
            "cache": {"path": str(root / "cache.db"), "auto_save": True},
        }

    def test_build_indexes_files_from_subdir_filelist(self, tmp_path):
        _mk(tmp_path / "rtl/a.sv", "module a; endmodule\n")
        _mk(tmp_path / "rtl/b.v", "module b; endmodule\n")
        fl = _mk(tmp_path / "filelist/project.f", "rtl/a.sv\nrtl/b.v\n")
        store = IndexStore(db_path=str(tmp_path / "cache.db"))

        IndexBuilder(self._config(tmp_path, fl), store).build()

        assert store.module_count == 2

    def test_zero_parsed_files_logs_error(self, tmp_path, caplog):
        fl = _mk(tmp_path / "filelist/project.f", "rtl/missing.sv\n")
        store = IndexStore(db_path=str(tmp_path / "cache.db"))

        with caplog.at_level(logging.ERROR):
            IndexBuilder(self._config(tmp_path, fl), store).build()

        assert store.module_count == 0
        assert "全部解析失败" in caplog.text
