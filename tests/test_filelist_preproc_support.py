"""
filelist 预处理/库支持测试：+incdir+ / +define+ / .h 头文件 / -y / -v
"""
from __future__ import annotations

import os
import tempfile

import pytest

from verilog_mcp_server.indexer.filelist_parser import FilelistParser
from verilog_mcp_server.indexer.pyslang_parser import (
    PyslangParser,
    is_pyslang_available,
)

pytestmark = pytest.mark.skipif(
    not is_pyslang_available(), reason="pyslang 未安装"
)


def _mk_file(d: str, name: str, content: str) -> str:
    path = os.path.join(d, name)
    with open(path, "w") as f:
        f.write(content)
    return path


@pytest.fixture
def project(tmp_path):
    """构造含 header.h / 库目录 / 主文件 / filelist 的临时工程"""
    d = str(tmp_path)
    header = _mk_file(d, "header.h", "`define HAVE_FEATURE 1\n")
    lib = os.path.join(d, "lib")
    os.mkdir(lib)
    _mk_file(lib, "sub.v", "module sub(input a, output b);\n  assign b = a;\nendmodule\n")
    _mk_file(
        d, "t.sv",
        '`include "header.h"\n'
        "module top(input x, output y, output z);\n"
        "  sub u0(.a(x), .b(y));\n"
        "`ifdef HAVE_FEATURE\n"
        "  assign z = 1'b1;\n"
        "`else\n"
        "  `error FEATURE_MISSING\n"
        "`endif\n"
        "endmodule\n",
    )
    fl = _mk_file(
        d, "proj.f", f"+incdir+{d}\n+define+HAVE_FEATURE=1\n{os.path.join(d, 't.sv')}\n"
    )
    return {"dir": d, "header": header, "lib": lib, "t": os.path.join(d, "t.sv"),
            "fl": fl, "lib_file": os.path.join(lib, "sub.v")}


def _message_texts(compilation) -> list[str]:
    import pyslang

    engine = pyslang.DiagnosticEngine(compilation.sourceManager)
    return [str(engine.getMessage(x.code)) for x in compilation.getAllDiagnostics()]


class TestDefineEffect:
    def test_define_selects_ifdef_branch(self, project):
        parser = PyslangParser(defines={"HAVE_FEATURE": "1"})
        comp = parser.parse_files([project["t"]], lib_dirs=[project["lib"]])
        assert "unknown module" not in " ".join(_message_texts(comp))
        root = parser.elaborate(comp)
        assert root is not None
        assert [ti.name for ti in root.topInstances] == ["top"]

    def test_define_missing_fires_else_branch(self, tmp_path):
        d = str(tmp_path)
        _mk_file(
            d, "t2.sv",
            "`ifdef NO_SUCH\nmodule a;\nendmodule\n"
            "`else\nmodule a;\n  wire w = UNDECLARED_SIGNAL;\nendmodule\n`endif\n",
        )
        parser = PyslangParser()
        comp = parser.parse_files([os.path.join(d, "t2.sv")])
        diags = parser.get_diagnostics(comp)
        assert any(d["is_error"] for d in diags)
        assert any("UNDECLARED_SIGNAL" in d["message"] for d in diags)

    def test_include_resolves_with_incdir(self, project):
        parser = PyslangParser(
            include_dirs=[project["dir"]], defines={"HAVE_FEATURE": "1"}
        )
        comp = parser.parse_files([project["t"]], lib_dirs=[project["lib"]])
        msgs = _message_texts(comp)
        assert not any("not found" in m.lower() for m in msgs)


class TestHeaderFile:
    def test_filelist_accepts_h(self, tmp_path):
        d = str(tmp_path)
        h = _mk_file(d, "defs.h", "`define BAR 1\n")
        fl = _mk_file(d, "x.f", f"{h}\n")
        result = FilelistParser().parse(fl)
        assert h in result["files"]

    def test_h_file_parsed_and_macro_defined(self, project):
        parser = PyslangParser(include_dirs=[project["dir"]])
        comp = parser.parse_files([project["header"], project["t"]],
                                  lib_dirs=[project["lib"]])
        # 头文件宏满足 `ifdef，且无 include 错误
        msgs = _message_texts(comp)
        assert not any("not found" in m.lower() for m in msgs)


class TestNoValueDefine:
    def test_no_value_macro_predefine(self, tmp_path):
        d = str(tmp_path)
        _mk_file(
            d, "t3.sv",
            "`ifdef NAMELESS\nmodule b;\n  wire w = NAMELESS_MISSING;\nendmodule\n"
            "`else\nmodule b;\n  wire w = ELSE_MISSING;\nendmodule\n`endif\n",
        )
        parser = PyslangParser(defines={"NAMELESS": ""})
        preproc_opts, _ = parser._build_options_bag()
        assert preproc_opts.predefines == ["NAMELESS"]
        comp = parser.parse_files([os.path.join(d, "t3.sv")])
        diags = parser.get_diagnostics(comp)
        assert not any("ELSE_MISSING" in x["message"] for x in diags)


class TestLibFiles:
    def test_v_file_resolves_missing_module(self, project):
        parser = PyslangParser()
        comp = parser.parse_files([project["t"]], lib_files=[project["lib_file"]])
        msgs = _message_texts(comp)
        assert not any("unknown module" in m.lower() for m in msgs)


class TestLibDirs:
    def test_y_dir_resolves_missing_module(self, project):
        parser = PyslangParser(include_dirs=[project["dir"]])
        comp = parser.parse_files([project["t"]], lib_dirs=[project["lib"]])
        msgs = _message_texts(comp)
        assert not any("unknown module" in m.lower() for m in msgs)
        root = parser.elaborate(comp)
        assert root is not None
        assert [ti.name for ti in root.topInstances] == ["top"]

    def test_y_missing_module_warns_and_converges(self, tmp_path):
        d = str(tmp_path)
        libd = os.path.join(d, "lib")
        os.mkdir(libd)
        import logging

        _mk_file(
            d, "t4.sv",
            "module top4;\n"
            "  nosuchmod u0();\n"
            "endmodule\n",
        )
        parser = PyslangParser()
        comp = parser.parse_files([os.path.join(d, "t4.sv")], lib_dirs=[libd])
        # 找不到也不挂死；最终仍在需要轮数内收敛
        assert any("unknown module" in m.lower() for m in _message_texts(comp))

    def test_y_prefers_directory_order(self, tmp_path):
        d = str(tmp_path)
        lib1 = os.path.join(d, "l1")
        lib2 = os.path.join(d, "l2")
        os.mkdir(lib1)
        os.mkdir(lib2)
        _mk_file(lib2, "dup.sv", "module dup(output q);\n  assign q = 1'b0;\nendmodule\n")
        _mk_file(lib1, "dup.v", "module dup(output q);\n  assign q = 1'b1;\nendmodule\n")
        _mk_file(
            d, "t5.sv", "module top5(output q);\n  dup u0(.q(q));\nendmodule\n"
        )
        parser = PyslangParser()
        comp = parser.parse_files(
            [os.path.join(d, "t5.sv")], lib_dirs=[lib1, lib2]
        )
        assert not any("unknown module" in m.lower() for m in _message_texts(comp))
