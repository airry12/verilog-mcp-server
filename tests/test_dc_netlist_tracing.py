"""DC 网表信号级追踪端到端测试

覆盖：转义标识符信号入库 → rtl_search_signal → fan_in / fan_out → where_used。
"""

from pathlib import Path

import pytest

from verilog_mcp_server.analysis.cross_ref import CrossReference
from verilog_mcp_server.analysis.dataflow import DataflowTracer
from verilog_mcp_server.database.index_store import IndexStore
from verilog_mcp_server.indexer.builder import IndexBuilder

STDCELL = r"""
module SDFFQXLX8 (CK, D, Q);
  input CK, D;
  output Q;
  reg q_int;
  always @(posedge CK) q_int <= D;
  assign Q = q_int;
endmodule

module AND2X2 (A, B, Y);
  input A, B;
  output Y;
  assign Y = A & B;
endmodule

module INVX4 (A, Y);
  input A;
  output Y;
  assign Y = ~A;
endmodule
"""

NETLIST = r"""
module top ( clk, rst_n, din, dout );
  input [7:0] din;
  input clk;
  input rst_n;
  output [7:0] dout;
  wire [7:0] \u_core/reg_q ;
  wire N0, N1, N2;

  SDFFQXLX8 \u_core/reg_q_reg[0]  ( .CK(clk), .D(N2), .Q(\u_core/reg_q [0]) );
  SDFFQXLX8 \u_core/reg_q_reg[1]  ( .CK(clk), .D(din[1]), .Q(\u_core/reg_q [1]) );
  AND2X2 U5 ( .A(din[0]), .B(rst_n), .Y(N0) );
  INVX4 U6 ( .A(N0), .Y(N1) );
  AND2X2 U7 ( .A(N1), .B(din[2]), .Y(N2) );

  assign dout[0] = \u_core/reg_q [0];
  assign dout[1] = \u_core/reg_q [1];
  assign dout[6:2] = 5'b0;
endmodule
"""


@pytest.fixture
def dc_store(tmp_path):
    (tmp_path / "top_netlist.v").write_text(NETLIST)
    (tmp_path / "stdcell.v").write_text(STDCELL)

    cfg = {
        "index": {
            "paths": [str(tmp_path)],
            "extensions": [".v"],
            "exclude_dirs": [],
            "exclude_files": [],
        },
        "cache": {
            "path": str(tmp_path / "cache.db"),
            "auto_load": False,
            "auto_save": False,
        },
        # 本测试只验证 tree-sitter 索引与追踪，不跑 pyslang
        "pyslang": {"enabled": False},
    }
    store = IndexStore(db_path=cfg["cache"]["path"])
    IndexBuilder(cfg, store).build()
    return store


def _walk(node):
    yield node
    for child in node.children:
        yield from _walk(child)


def test_escaped_signal_indexed(dc_store):
    mod = dc_store.get_module("top")
    signals = {s.name: s for s in mod.signals}
    assert "u_core/reg_q" in signals
    assert signals["u_core/reg_q"].width_range == "[7:0]"


def test_search_signal_accepts_escaped_variants(dc_store):
    for query in ("reg_q", "u_core/reg_q", r"\u_core/reg_q", r"\u_core/reg_q [0]"):
        results = dc_store.search_signals(query)
        assert any(
            mod.name == "top" and sig == "u_core/reg_q"
            for mod, sig in results
        ), f"query {query!r} did not find escaped net"


def test_fan_in_escaped_net(dc_store):
    tracer = DataflowTracer(dc_store)

    result = tracer.trace_signal("u_core/reg_q", "top", "fan_in", max_depth=5)
    nodes = list(_walk(result.root))
    assert result.nodes_count > 1
    assert any(
        n.role == "instance_output_cross" and n.module_name == "SDFFQXLX8"
        for n in nodes
    )

    # 用户直接粘贴网表中的转义写法也应可用
    result2 = tracer.trace_signal(r"\u_core/reg_q [0]", "top", "fan_in", max_depth=5)
    assert result2.nodes_count > 1


def test_fan_out_from_plain_port(dc_store):
    tracer = DataflowTracer(dc_store)
    result = tracer.trace_signal("din", "top", "fan_out", max_depth=5)
    roles = {n.role for n in _walk(result.root)}
    assert "instance_input_cross" in roles


def test_fan_out_escaped_net(dc_store):
    tracer = DataflowTracer(dc_store)
    result = tracer.trace_signal("u_core/reg_q", "top", "fan_out", max_depth=5)
    nodes = list(_walk(result.root))
    assert any(n.role == "assign_lhs" and n.signal_name.startswith("dout") for n in nodes)


def test_where_used_escaped_signal(dc_store):
    cr = CrossReference(dc_store)

    usages = cr.where_used_signal("u_core/reg_q")
    types = {u.usage_type for u in usages}
    assert "signal_declaration" in types
    assert "assign_rhs" in types
    assert "instance_connection" in types

    # 转义 + 位选查询也归一化到同一个网络
    usages2 = cr.where_used_signal(r"\u_core/reg_q [0]")
    assert any(u.usage_type == "signal_declaration" for u in usages2)
