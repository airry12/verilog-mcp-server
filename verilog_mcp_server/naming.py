"""信号名规范化工具

Verilog 转义标识符以反斜杠开头、以空白结束，位选在名字之外：

    \\u_core/reg_q [0]  -> 转义名 "u_core/reg_q" + 位选 [0]
    \\pre_reg[0]        -> 转义名 "pre_reg[0]"（括号属于名字本身）

普通标识符的位选不属于名字：

    din[1]   -> din
    bus[3:0] -> bus

索引入库和追踪匹配统一使用 canonical 形式，避免同一网络因书写方式
不同（带/不带反斜杠、带/不带位选）而无法关联。
"""

from __future__ import annotations


def canonical_signal_name(text: str) -> str:
    """将信号名归一为可比较的基名（不改大小写）"""
    s = (text or "").strip()
    if not s:
        return ""

    if s.startswith("\\"):
        # 转义标识符在第一个空白处结束
        token = s.split(None, 1)[0]
        return token[1:]

    # 普通标识符：去掉尾部 [..] 位选/部分选择（支持嵌套括号）
    while s.endswith("]"):
        depth = 0
        start = -1
        for i in range(len(s) - 1, -1, -1):
            ch = s[i]
            if ch == "]":
                depth += 1
            elif ch == "[":
                depth -= 1
                if depth == 0:
                    start = i
                    break
        if start <= 0:
            break
        s = s[:start].strip()

    return s


def signal_names_equal(a: str, b: str) -> bool:
    """按 canonical 形式比较两个信号名"""
    return canonical_signal_name(a) == canonical_signal_name(b)
