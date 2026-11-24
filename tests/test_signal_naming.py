"""Tests for naming.canonical_signal_name"""

import pytest

from verilog_mcp_server.naming import canonical_signal_name, signal_names_equal


@pytest.mark.parametrize("raw,expected", [
    (r"\u_core/reg_q [0]", "u_core/reg_q"),
    (r"\u_core/reg_q", "u_core/reg_q"),
    (r"\u_core/reg_q ", "u_core/reg_q"),
    (r"\pre_reg[0]", "pre_reg[0]"),
    (r"\pre_reg[0] ", "pre_reg[0]"),
    (r"\a.b/c", "a.b/c"),
    ("din[1]", "din"),
    ("din [1]", "din"),
    ("bus[3:0]", "bus"),
    ("top.u.sig[3]", "top.u.sig"),
    ("reg_q", "reg_q"),
    ("", ""),
])
def test_canonical_signal_name(raw, expected):
    assert canonical_signal_name(raw) == expected


def test_escaped_brackets_are_part_of_name():
    # 转义名中的括号属于名字，不能被当作位选剥离
    assert canonical_signal_name(r"\pre_reg[0]") == "pre_reg[0]"
    assert canonical_signal_name(r"\pre_reg[0] [2]") == "pre_reg[0]"


def test_signal_names_equal():
    assert signal_names_equal(r"\u_core/reg_q [0]", "u_core/reg_q")
    assert signal_names_equal("din[3]", "din")
    assert not signal_names_equal("din", "dout")
    assert not signal_names_equal(r"\pre_reg[0]", "pre_reg")
