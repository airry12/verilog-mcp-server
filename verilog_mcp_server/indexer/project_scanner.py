"""
项目文件扫描器 — 发现 .v / .sv / .svh 文件
"""

from __future__ import annotations
import fnmatch
import logging
import os
from pathlib import Path
from typing import Optional

from .filelist_parser import FilelistParser

logger = logging.getLogger(__name__)


class ProjectScanner:
    """扫描项目目录，按扩展名和排除规则过滤 RTL 文件"""

    def __init__(self, config: dict):
        self.paths: list[str] = config.get("paths", [])
        self.extensions: list[str] = config.get("extensions", [".v", ".sv", ".svh"])
        self.exclude_dirs: list[str] = config.get("exclude_dirs", [])
        # 始终排除 EDA 输出目录
        if ".verilog_mcp" not in self.exclude_dirs:
            self.exclude_dirs.append(".verilog_mcp")
        self.exclude_files: list[str] = config.get("exclude_files", [])
        # filelist 相对路径的工程根（默认当前工作目录）
        self.filelist_base_dir: str | None = config.get("filelist_base_dir")

    def scan(self) -> tuple[list[Path], list[str], dict[str, str]]:
        """
        扫描所有配置路径，返回匹配的 RTL 文件列表及 filelist 元数据

        Returns:
            (files, incdirs, defines) 三元组
            - files: RTL 文件列表
            - incdirs: .f 文件中收集的 +incdir+ 路径
            - defines: .f 文件中收集的 +define+ 宏定义
        
        另外通过属性暴露库信息（不破坏既有三元组返回签名）：
            self.lib_files: -v 引用的库文件列表
            self.lib_dirs: -y 引用的库目录列表
        """
        files: list[Path] = []
        seen: set[str] = set()
        all_incdirs: list[str] = []
        all_defines: dict[str, str] = {}
        all_lib_files: list[str] = []
        all_lib_dirs: list[str] = []

        for path_str in self.paths:
            base = Path(path_str).expanduser().resolve()
            if not base.exists():
                logger.warning(f"路径不存在: {base}")
                continue
            if base.is_file():
                if self._is_filelist(base):
                    fpaths, incdirs, defines, lib_files, lib_dirs = self._expand_filelist(base)
                    for fpath_str in fpaths:
                        fpath = Path(fpath_str)
                        if str(fpath) not in seen:
                            files.append(fpath)
                            seen.add(str(fpath))
                    for d in incdirs:
                        if d not in all_incdirs:
                            all_incdirs.append(d)
                    all_defines.update(defines)
                    for lf in lib_files:
                        if lf not in all_lib_files:
                            all_lib_files.append(lf)
                    for ld in lib_dirs:
                        if ld not in all_lib_dirs:
                            all_lib_dirs.append(ld)
                    continue
                if self._matches_ext(base) and str(base) not in seen:
                    files.append(base)
                    seen.add(str(base))
                continue

            # 递归扫描目录
            for fpath in sorted(base.rglob("*")):
                if not fpath.is_file():
                    continue
                if str(fpath) in seen:
                    continue
                if not self._matches_ext(fpath):
                    continue
                if self._is_excluded(fpath):
                    continue
                files.append(fpath)
                seen.add(str(fpath))

        logger.info(f"扫描完成: 共发现 {len(files)} 个 RTL 文件")
        if all_incdirs:
            logger.info(f"filelist include dirs: {len(all_incdirs)} 个")
        if all_defines:
            logger.info(f"filelist defines: {len(all_defines)} 个")
        if all_lib_files:
            logger.info(f"filelist lib files (-v): {len(all_lib_files)} 个")
        if all_lib_dirs:
            logger.info(f"filelist lib dirs (-y): {len(all_lib_dirs)} 个")

        # 库信息通过属性暴露，保持 scan() 三元组返回签名不变
        self.lib_files = all_lib_files
        self.lib_dirs = all_lib_dirs

        return files, all_incdirs, all_defines

    def _is_filelist(self, fpath: Path) -> bool:
        """检查是否为 .f 文件列表"""
        return fpath.suffix.lower() == ".f"

    def _expand_filelist(self, fpath: Path) -> tuple[list[str], list[str], dict[str, str], list[str], list[str]]:
        """解析 .f 文件并返回 (文件路径列表, incdirs, defines, lib_files, lib_dirs)"""
        parser = FilelistParser()
        try:
            result = parser.parse(str(fpath), base_dir=self.filelist_base_dir)
            rtl_files = result.get("files", [])
            incdirs = result.get("incdirs", [])
            defines = result.get("defines", {})
            lib_files = result.get("lib_files", [])
            lib_dirs = result.get("lib_dirs", [])
            logger.info(
                f"文件列表 {fpath.name}: {len(rtl_files)} 文件, {len(incdirs)} incdirs, "
                f"{len(defines)} defines, {len(lib_files)} lib_files, {len(lib_dirs)} lib_dirs")
            return rtl_files, incdirs, defines, lib_files, lib_dirs
        except Exception as e:
            logger.warning(f"解析文件列表失败 {fpath}: {e}")
            return [], [], {}, [], []

    def _matches_ext(self, fpath: Path) -> bool:
        """检查文件扩展名是否匹配"""
        return fpath.suffix.lower() in self.extensions

    def _is_excluded(self, fpath: Path) -> bool:
        """检查文件是否被排除"""
        # 检查父目录是否在排除列表中
        for parent in fpath.parents:
            if parent.name in self.exclude_dirs:
                return True
        # 检查文件名通配符
        for pattern in self.exclude_files:
            if fnmatch.fnmatch(fpath.name, pattern):
                return True
        return False
