"""
AST 表达式信号引用提取器 (Expression Walker)

用 tree-sitter 解析表达式片段，递归遍历 AST 节点，
提取所有信号引用（simple_identifier / hierarchical_identifier / escaped_identifier），
过滤关键字和数字常量。

索引与追踪统一使用 canonical 信号名（见 naming.canonical_signal_name）：
    \\u_core/reg_q [0] -> u_core/reg_q
    \\pre_reg[0]       -> pre_reg[0]
    din[1]            -> din
"""

from __future__ import annotations
import re

from ..naming import canonical_signal_name

# Lazy import to avoid loading tree-sitter unless needed
_tree_sitter_parser = None
_tree_sitter_unavailable = False


def _get_parser():
    """延迟加载 systemverilog parser（模块级单例）"""
    global _tree_sitter_parser, _tree_sitter_unavailable

    if _tree_sitter_parser is not None:
        return _tree_sitter_parser
    if _tree_sitter_unavailable:
        return None

    # 项目标准依赖，与 indexer/verilog_parser.py 保持一致
    try:
        from tree_sitter_language_pack import get_parser
        _tree_sitter_parser = get_parser("systemverilog")
        return _tree_sitter_parser
    except Exception:
        pass

    # 兼容旧环境：直接安装 tree_sitter_systemverilog 的情况
    try:
        import tree_sitter_systemverilog as tssv
        from tree_sitter import Language, Parser
        _tree_sitter_parser = Parser(Language(tssv.language()))
        return _tree_sitter_parser
    except Exception:
        _tree_sitter_unavailable = True
        return None


def _root_node(tree):
    """兼容 tree.root_node 为属性或方法两种 API"""
    root = tree.root_node
    return root() if callable(root) else root


def _node_text(node, source: bytes) -> str:
    """按 byte_range 取节点文本（source 为 UTF-8 编码后的表达式）"""
    try:
        br = node.byte_range()
        return source[br.start:br.end].decode("utf-8", errors="replace")
    except (AttributeError, TypeError, IndexError):
        return ""


_KEYWORDS = {
    "if", "else", "for", "while", "case", "endcase", "casez", "casex",
    "begin", "end", "repeat", "forever", "posedge", "negedge",
    "or", "and", "not", "xor", "nand", "nor", "xnor",
    "input", "output", "inout", "wire", "reg", "logic",
    "assign", "always", "always_comb", "always_ff", "always_latch",
    "module", "endmodule", "parameter", "localparam",
    "integer", "real", "time", "genvar", "generate", "endgenerate",
    "fork", "join", "disable", "wait", "assert", "assume", "cover",
    "property", "sequence", "signed", "unsigned",
    "typedef", "enum", "struct", "union", "package", "import", "export",
    "function", "endfunction", "task", "endtask",
}

_CONSTANT_RE = re.compile(
    r"^\d+'[bBdDhHoO][0-9a-fA-F_xXzZ?]+$"  # sized literal
    r"|^'[bBdDhHoO][0-9a-fA-F_xXzZ?]+$"    # unsized literal
    r"|^\d+$"                                 # plain integer
)

_IDENTIFIER_KINDS = ("simple_identifier", "escaped_identifier",
                     "hierarchical_identifier")

# 裸表达式在 systemverilog 语法中没有合法上下文，直接 parse 会把标识符
# 误判为 level_symbol（例如 "a + b" 只剩 a）。包进 assign/always 后再解析。
_EXPR_WRAPPER = "module __expr_m; wire __expr_w; assign __expr_w = {expr} ; endmodule"
_EVENT_WRAPPER = "module __expr_m; always @({expr}) begin end endmodule"
_WRAPPER_NAMES = {"__expr_m", "__expr_w"}


def _is_constant(name: str) -> bool:
    return bool(_CONSTANT_RE.match(name))


def _parse_text(parser, text: str):
    """解析文本，返回 (root_node, utf8 bytes)；失败返回 None"""
    try:
        tree = parser.parse(text)
    except TypeError:
        # 旧版 tree_sitter Parser 只接受 bytes
        try:
            tree = parser.parse(text.encode("utf-8"))
        except Exception:
            return None
    except Exception:
        return None
    return _root_node(tree), text.encode("utf-8")


def _find_net_assignment_rhs(root, source: bytes):
    """找到 assign __expr_w = <expr> 的 RHS expression 节点"""
    found = []

    def _walk(node):
        if node.kind() == "net_assignment":
            lhs = ""
            rhs = None
            for i in range(node.child_count()):
                child = node.child(i)
                if child.kind() == "net_lvalue":
                    lhs = _node_text(child, source)
                elif child.kind() == "expression":
                    rhs = child
            if lhs == "__expr_w" and rhs is not None:
                found.append(rhs)
        for i in range(node.child_count()):
            _walk(node.child(i))

    _walk(root)
    return found[0] if found else None


def _find_event_control(root, source: bytes):
    """找到 always @(...) 的 event_control 节点"""
    found = []

    def _walk(node):
        if node.kind() == "event_control":
            found.append(node)
            return
        for i in range(node.child_count()):
            _walk(node.child(i))

    _walk(root)
    return found[0] if found else None


def _walk_signal_refs(node, source: bytes) -> list[str]:
    """遍历 AST，抽取 signal 引用（去重保序）"""
    seen: set[str] = set()
    result: list[str] = []

    def _add(name: str) -> None:
        if name and name not in _WRAPPER_NAMES and name not in seen:
            seen.add(name)
            result.append(name)

    def _walk(n, depth: int = 0):
        if depth > 50:
            return
        kind = n.kind()

        if kind in _IDENTIFIER_KINDS:
            raw = _node_text(n, source)
            name = raw if kind == "simple_identifier" else canonical_signal_name(raw)

            if kind == "simple_identifier":
                if name.lower() in _KEYWORDS or _is_constant(name):
                    return
            elif not name or _is_constant(name):
                return

            _add(name)

            if kind == "hierarchical_identifier":
                # 位选索引表达式可能作为 hierarchical_identifier 的子节点，
                # 继续遍历非标识符子节点以捕获 idx 等信号；标识符子节点已由
                # 完整层级名覆盖，避免 a.b 同时产生 a、b。
                for i in range(n.child_count()):
                    child = n.child(i)
                    if child.kind() not in ("simple_identifier", "escaped_identifier"):
                        _walk(child, depth + 1)
            return

        for i in range(n.child_count()):
            _walk(n.child(i), depth + 1)

    _walk(node)
    return result


def extract_signal_refs(expr_text: str) -> list[str]:
    """解析表达式文本，返回其中引用的信号名列表（去重保持首次出现顺序）

    如果 tree-sitter 不可用，回退到基于正则的简单提取。
    """
    parser = _get_parser()
    if parser is None:
        return _fallback_extract(expr_text)

    # 表达式上下文
    parsed = _parse_text(parser, _EXPR_WRAPPER.format(expr=expr_text))
    if parsed:
        root, source = parsed
        rhs = _find_net_assignment_rhs(root, source)
        if rhs is not None:
            refs = _walk_signal_refs(rhs, source)
            if refs:
                return refs

    # 敏感列表 / event 上下文（posedge clk or negedge rst_n、@* 等）
    parsed = _parse_text(parser, _EVENT_WRAPPER.format(expr=expr_text))
    if parsed:
        root, source = parsed
        event = _find_event_control(root, source)
        if event is not None:
            return _walk_signal_refs(event, source)

    return _fallback_extract(expr_text)


def _fallback_extract(expr_text: str) -> list[str]:
    """回退：基于正则的表达式信号提取（正确处理转义标识符）"""
    seen: set[str] = set()
    result: list[str] = []

    def _add(name: str) -> None:
        if name and name not in seen:
            seen.add(name)
            result.append(name)

    # 1. 先摘出转义标识符：从 \ 到第一个空白，括号/点/斜杠都属于名字
    plain_parts: list[str] = []
    i = 0
    text = expr_text
    while i < len(text):
        if text[i] == "\\":
            j = i + 1
            while j < len(text) and not text[j].isspace():
                j += 1
            _add(canonical_signal_name(text[i:j]))
            plain_parts.append(" ")
            i = j
        else:
            plain_parts.append(text[i])
            i += 1

    # 2. 普通文本按运算符切分
    plain = "".join(plain_parts).replace("{", " ").replace("}", " ")
    for token in re.split(r'[\s+\-*/&|^%<>()\[\]:;,!~=]+', plain):
        token = token.strip()
        if not token or _is_constant(token) or token.lower() in _KEYWORDS:
            continue
        if token[0].isalpha() or token[0] == "_":
            _add(token)

    return result
