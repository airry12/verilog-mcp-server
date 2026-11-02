"""
EDA 文件列表解析器 — 解析 .f 文件列表格式
"""

from __future__ import annotations
import logging
import os
import re
import shlex
from pathlib import Path

logger = logging.getLogger(__name__)

# 行内注释：行首或空白后的 //
_COMMENT_RE = re.compile(r"(^|\s)//.*$")


class FilelistParser:
    """解析 EDA .f 文件列表，提取文件路径和配置指令"""

    MAX_INCLUDE_DEPTH = 5

    def parse(self, filelist_path: str, base_dir: str | None = None) -> dict:
        """解析 .f 文件，返回 files, incdirs, defines, lib_files, lib_dirs

        Args:
            filelist_path: .f 文件路径
            base_dir: 相对路径的工程根（默认使用当前工作目录）。filelist
                所在目录始终作为第二候选基准。

        Returns:
            dict with keys: files, incdirs, defines, lib_files, lib_dirs
        """
        root_dir = os.path.abspath(base_dir) if base_dir else os.getcwd()
        return self._parse_file(filelist_path, depth=0, root_dir=root_dir)

    def _parse_file(self, filelist_path: str, depth: int = 0,
                    root_dir: str | None = None) -> dict:
        """解析单个 .f 文件（支持递归 -f / -F）"""
        result: dict[str, list[str] | dict[str, str]] = {
            "files": [],
            "incdirs": [],
            "defines": {},
            "lib_files": [],
            "lib_dirs": [],
        }

        file_dir = os.path.dirname(os.path.abspath(filelist_path))
        # 候选基准：继承的工程根优先，其次当前 filelist 所在目录
        search_dirs = self._candidate_dirs(root_dir, file_dir)

        try:
            with open(filelist_path, "r", encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
        except (OSError, IOError) as e:
            logger.warning(f"无法读取文件列表 {filelist_path}: {e}")
            return result

        for raw_line in lines:
            line = self._strip_comment(raw_line).strip()
            if not line:
                continue

            tokens = self._split_tokens(line)
            if not tokens:
                continue

            cmd = tokens[0]

            if cmd in ("-f", "-F", "-file"):
                if depth < self.MAX_INCLUDE_DEPTH and len(tokens) >= 2:
                    sub_path = self._resolve_path(
                        tokens[1], search_dirs, fallback_dir=file_dir)
                    if sub_path:
                        # -f 继承父级基准；-F 以子 filelist 目录为基准
                        sub_root = os.path.dirname(sub_path) if cmd == "-F" else root_dir
                        sub_result = self._parse_file(
                            sub_path, depth + 1, root_dir=sub_root)
                        for key in ("files", "incdirs", "lib_files", "lib_dirs"):
                            result[key].extend(sub_result[key])
                        result["defines"].update(sub_result["defines"])

            elif cmd.startswith("+incdir+"):
                # 标准写法 +incdir+dir1+dir2；同时兼容空格分隔的多个目录
                values = [cmd[len("+incdir+"):], *tokens[1:]]
                for value in values:
                    for part in value.split("+"):
                        if not part:
                            continue
                        abs_path = self._resolve_path(
                            part, search_dirs, fallback_dir=file_dir)
                        if abs_path and abs_path not in result["incdirs"]:
                            result["incdirs"].append(abs_path)

            elif cmd == "-v":
                for tok in tokens[1:]:
                    abs_path = self._resolve_path(
                        tok, search_dirs, fallback_dir=file_dir)
                    if abs_path and abs_path not in result["lib_files"]:
                        result["lib_files"].append(abs_path)

            elif cmd == "-y":
                for tok in tokens[1:]:
                    abs_path = self._resolve_path(
                        tok, search_dirs, fallback_dir=file_dir)
                    if abs_path and abs_path not in result["lib_dirs"]:
                        result["lib_dirs"].append(abs_path)

            elif cmd.startswith("+define+"):
                # 同一行可能包含多个 +define+ 宏
                for tok in tokens:
                    if not tok.startswith("+define+"):
                        continue
                    define_str = tok[len("+define+"):]
                    if define_str:
                        key, _, value = define_str.partition("=")
                        result["defines"][key] = value

            elif not cmd.startswith("-") and not cmd.startswith("+"):
                # 普通文件行：一行可能列出多个文件
                for tok in tokens:
                    abs_path = self._resolve_path(
                        tok, search_dirs, fallback_dir=file_dir)
                    if abs_path and abs_path not in result["files"]:
                        if self._is_rtl_file(abs_path):
                            result["files"].append(abs_path)

        return result

    @staticmethod
    def _candidate_dirs(*dirs: str | None) -> list[str]:
        """去重并保持顺序的候选基准目录列表"""
        result: list[str] = []
        for d in dirs:
            if d and d not in result:
                result.append(d)
        return result

    @classmethod
    def _resolve_path(cls, path: str, search_dirs: list[str],
                      fallback_dir: str | None = None) -> str | None:
        """解析相对路径为绝对路径

        依次尝试 search_dirs，返回第一个实际存在的候选；全部不存在时
        回退到 fallback_dir（保持旧行为，便于诊断输出）。
        """
        if not path:
            return None
        path = os.path.expandvars(path)
        if os.path.isabs(path):
            return os.path.normpath(path)

        candidates = [os.path.normpath(os.path.join(d, path)) for d in search_dirs]
        for candidate in candidates:
            if os.path.exists(candidate):
                return candidate
        if fallback_dir:
            return os.path.normpath(os.path.join(fallback_dir, path))
        return candidates[0] if candidates else None

    @staticmethod
    def _split_tokens(line: str) -> list[str]:
        """拆分一行，支持引号路径与行内 # 注释"""
        try:
            return shlex.split(line, comments=True, posix=True)
        except ValueError:
            # 引号不配对时降级为空白拆分，避免中断整个 filelist
            return line.split()

    @staticmethod
    def _strip_comment(line: str) -> str:
        """移除行注释 // 和 #"""
        line = _COMMENT_RE.sub("", line)
        if line.lstrip().startswith("#"):
            return ""
        return line

    @staticmethod
    def _is_rtl_file(path: str) -> bool:
        """检查是否为 RTL 文件"""
        ext = os.path.splitext(path)[1].lower()
        return ext in (".v", ".sv", ".svh", ".vh", ".h", ".vlog", ".vo")
