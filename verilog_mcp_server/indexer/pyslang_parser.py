"""
pyslang 解析器封装 — 提供与现有 verilog_parser.py 风格一致的解析接口

pyslang 是 slang 编译器前端的 Python 绑定，提供完整的 elaboration 能力：
- 预处理（宏展开、条件编译选择）
- 参数求值
- generate 展开
- 类型检查

使用方式：
    parser = PyslangParser(include_dirs=["/path"], defines={"DEBUG": "1"})
    compilation = parser.parse_files(["/path/top.sv"])
    design_root = parser.elaborate(compilation)
    diagnostics = parser.get_diagnostics(compilation)
"""

from __future__ import annotations

import logging
import os
import traceback
from pathlib import Path
from typing import Optional

try:
    import pyslang

    PYSLANG_AVAILABLE = True
except ImportError:
    PYSLANG_AVAILABLE = False
    pyslang = None  # type: ignore

logger = logging.getLogger(__name__)

# 库目录 -y 探测时的候选扩展名（按优先级）
LIB_EXTENSIONS = (".v", ".sv", ".svh")
# -y 迭代补齐的最大轮数
MAX_LIBDIR_ITERATIONS = 5


class PyslangParser:
    """封装 pyslang 的解析和 elaboration 流程

    Args:
        include_dirs: include 搜索路径列表
        defines: 预定义宏字典 {name: value}
        top_module: 指定顶层模块名（可选）
    """

    def __init__(
        self,
        include_dirs: Optional[list[str]] = None,
        defines: Optional[dict[str, str]] = None,
        top_module: str = "",
    ):
        if not PYSLANG_AVAILABLE:
            raise RuntimeError("pyslang 未安装，无法创建 PyslangParser")

        self.include_dirs = include_dirs or []
        self.defines = defines or {}
        self.top_module = top_module

    def parse_files(
        self,
        file_paths: list[str],
        lib_files: Optional[list[str]] = None,
        lib_dirs: Optional[list[str]] = None,
    ) -> Optional["pyslang.ast.Compilation"]:
        """解析多个文件并返回 Compilation 对象

        pyslang 的 Compilation 接受整个设计的文件列表，内部自动处理
        跨文件引用（`include、import、实例化）。

        Args:
            file_paths: RTL 文件路径列表
            lib_files: -v 引用的库文件列表（在主文件之后追加解析）
            lib_dirs: -y 引用的库目录列表（应用层模拟，见 _resolve_missing_modules）

        Returns:
            Compilation 对象，解析失败时返回 None
        """
        if not file_paths:
            logger.warning("无文件可解析")
            return None

        # 构建预处理选项（include 路径 + 预定义宏）与编译选项，放入 Bag
        # 注意：Bag 必须传给 SyntaxTree.fromFile，否则 +incdir+/+define+ 不生效
        preproc_opts, bag = self._build_options_bag()

        # 共享 SourceManager：所有 SyntaxTree/诊断使用同一份，避免路径二次展开
        # 注意：必须持有引用，否则被 GC 后 tree 文本缓冲失效（name 读取乱码）
        source_manager = pyslang.SourceManager()
        self._source_manager = source_manager

        # 主文件 + -v 库文件
        all_paths = list(file_paths)
        for lf in lib_files or []:
            if lf not in all_paths:
                all_paths.append(lf)

        successful = 0
        trees = []
        def _parse(fp):
            nonlocal successful
            path = Path(fp)
            if not path.exists():
                logger.warning(f"文件不存在，跳过: {fp}")
                return
            try:
                tree = pyslang.syntax.SyntaxTree.fromFile(str(path), source_manager, bag)
                if tree:
                    trees.append(tree)
                    successful += 1
            except Exception as e:
                logger.warning(f"解析文件失败 {fp}: {e}")

        for fp in all_paths:
            _parse(fp)

        if successful == 0:
            logger.error("所有文件解析失败")
            return None

        # -y 库目录：应用层模拟，迭代补齐缺失模块（staging compilation）
        if lib_dirs:
            self._resolve_missing_modules(trees, lib_dirs, source_manager, bag)

        # 最终 Compilation：每轮 staging elaboration 会固化 Compilation，
        # 因此结果 compilation 只建一次（getRoot 固化后无法再加入 tree）
        compilation = pyslang.ast.Compilation(bag)
        for tree in trees:
            compilation.addSyntaxTree(tree)

        logger.info(f"pyslang 解析完成: {successful}/{len(all_paths)} 文件")
        return compilation

    def _build_options_bag(self):
        """构建包含 +incdir+ 与 +define+ 的预处理选项 Bag，同时可用于
        SyntaxTree.fromFile 与 Compilation（syntax tree 独立预处理，
        只把 Bag 挂到 Compilation 上不会生效）。

        Returns:
            (preproc_opts, bag) 元组
        """
        preproc_opts = pyslang.parsing.PreprocessorOptions()
        preproc_opts.additionalIncludePaths = [Path(p) for p in self.include_dirs]

        # 无值宏只拼名字，避免 NAME= 形式的空值歧义
        # 注意：pybind 对 predefines 的 get 返回副本，append 会丢失，必须整体赋值
        preproc_opts.predefines = [
            f"{name}={value}" if value else name
            for name, value in self.defines.items()
        ]

        comp_opts = pyslang.ast.CompilationOptions()
        comp_opts.maxGenerateSteps = 1_000_000
        comp_opts.maxInstanceDepth = 1_000
        comp_opts.maxInstanceArray = 1_000_000

        if self.top_module:
            comp_opts.topModules = {self.top_module}

        bag = pyslang.Bag()
        bag.compilationOptions = comp_opts
        bag.preprocessorOptions = preproc_opts
        return preproc_opts, bag

    def _resolve_missing_modules(
        self,
        trees: list["pyslang.syntax.SyntaxTree"],
        lib_dirs: list[str],
        source_manager: "pyslang.SourceManager",
        bag: pyslang.Bag,
    ) -> None:
        """模拟 -y 库目录语义：迭代补齐缺失模块

        流程：staging Compilation + trees → elaboration → 收集 UnknownModule
        诊断（诊断参数即模块名）→ 在 lib_dirs 探测 <name>.{v,sv,svh} →
        追加解析为 tree → 重新 elaboration，直到无缺失或达到上限轮数。

        注：compilation.getRoot() 后会被 finalize，无法再 addSyntaxTree，
        且 SyntaxTree 可跨 Compilation 复用，因此每轮重建 staging Compilation。
        """
        resolved_files: set[str] = set()

        for _ in range(MAX_LIBDIR_ITERATIONS):
            staging = pyslang.ast.Compilation(bag)
            for tree in trees:
                staging.addSyntaxTree(tree)

            missing: list[str] = []
            try:
                staging.getRoot()  # 触发 elaboration
                for dg in staging.getAllDiagnostics():
                    if "UnknownModule" in str(dg.code):
                        args = list(dg.args) if dg.args else []
                        if args:
                            missing.append(str(args[0]))
            except Exception as e:
                logger.warning(f"-y 迭代 elaboration 失败: {e}")
                return

            if not missing:
                return

            found = 0
            for mod_name in dict.fromkeys(missing):  # 去重保序
                hit = self._find_in_libdirs(mod_name, lib_dirs, resolved_files)
                if hit:
                    try:
                        tree = pyslang.syntax.SyntaxTree.fromFile(hit, source_manager, bag)
                        if tree:
                            trees.append(tree)
                            resolved_files.add(hit)
                            found += 1
                    except Exception as e:
                        logger.warning(f"解析库文件失败 {hit}: {e}")
                else:
                    logger.warning(f"模块 {mod_name} 在 libdirs 中未找到对应文件")

            if found == 0:
                return  # 无可补文件直接收敛

    @staticmethod
    def _find_in_libdirs(mod_name: str, lib_dirs: list[str], skip: set[str]) -> Optional[str]:
        """在 -y 目录中探测 <mod_name>.{v,sv,svh}，按目录顺序取首个命中"""
        for d in lib_dirs:
            for ext in LIB_EXTENSIONS:
                candidate = os.path.join(d, mod_name + ext)
                if os.path.isfile(candidate) and candidate not in skip:
                    return candidate
        return None

    def elaborate(
        self, compilation: "pyslang.ast.Compilation", top_module: str = ""
    ) -> Optional["pyslang.ast.RootSymbol"]:
        """获取 elaborated design root

        Args:
            compilation: Compilation 对象
            top_module: 指定顶层模块（覆盖构造时传入的）

        Returns:
            RootSymbol（elaborated design root），失败时返回 None
        """
        if compilation is None:
            return None

        try:
            root = compilation.getRoot()
            if root:
                logger.info(f"pyslang elaboration 完成: {len(root.topInstances)} 个顶层实例")
            return root
        except Exception as e:
            logger.error(f"pyslang elaboration 失败: {e}")
            return None

    def get_diagnostics(self, compilation: "pyslang.ast.Compilation") -> list[dict]:
        """提取 Compilation 中的错误/警告信息

        Args:
            compilation: Compilation 对象

        Returns:
            诊断信息列表，每项包含 severity、message、location、code
        """
        if compilation is None:
            return []

        diagnostics = compilation.getAllDiagnostics()
        result = []

        engine = pyslang.DiagnosticEngine(compilation.sourceManager)
        severity_map = {
            pyslang.DiagnosticSeverity.Error: "error",
            pyslang.DiagnosticSeverity.Warning: "warning",
            pyslang.DiagnosticSeverity.Note: "note",
            pyslang.DiagnosticSeverity.Fatal: "fatal",
            pyslang.DiagnosticSeverity.Ignored: "ignored",
        }

        for diag in diagnostics:
            try:
                loc = diag.location
                loc_str = ""
                if loc:
                    try:
                        loc_str = f"{loc.bufferName}:{loc.line}:{loc.column}"
                    except AttributeError:
                        loc_str = str(loc)

                msg = engine.getMessage(diag.code)
                # 格式化消息参数
                try:
                    if diag.args and msg:
                        msg = msg.format(*diag.args)
                except Exception:
                    pass

                severity = engine.getSeverity(diag.code, loc) if loc else pyslang.DiagnosticSeverity.Warning

                result.append({
                    "severity": severity_map.get(severity, "unknown"),
                    "message": msg or str(diag.code),
                    "location": loc_str,
                    "code": str(diag.code),
                    "is_error": severity
                    in (pyslang.DiagnosticSeverity.Error, pyslang.DiagnosticSeverity.Fatal),
                })
            except Exception as e:
                logger.debug(f"处理诊断信息时出错: {e}")
                result.append({
                    "severity": "unknown",
                    "message": str(diag.code),
                    "location": "",
                    "code": str(diag.code),
                    "is_error": diag.isError() if hasattr(diag, "isError") else False,
                })

        return result


def is_pyslang_available() -> bool:
    """检查 pyslang 是否可用"""
    return PYSLANG_AVAILABLE


def get_pyslang_version() -> str:
    """获取 pyslang 版本号，未安装时返回空字符串"""
    if not PYSLANG_AVAILABLE:
        return ""
    return getattr(pyslang, "__version__", "unknown")
