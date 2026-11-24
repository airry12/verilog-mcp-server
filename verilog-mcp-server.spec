# -*- mode: python ; coding: utf-8 -*-
import os
import sys

from PyInstaller.utils.hooks import collect_all

datas = [
    ('verilog_mcp_server/config.yaml', 'verilog_mcp_server'),
    ('verilog_mcp_server/templates', 'verilog_mcp_server/templates'),
    ('tree-sitter-cache', 'tree-sitter-cache'),
]

binaries = []

hiddenimports = [
    'verilog_mcp_server',
    'verilog_mcp_server.server',
    'verilog_mcp_server.database',
    'verilog_mcp_server.database.models',
    'verilog_mcp_server.database.index_store',
    'verilog_mcp_server.database.errors',
    'verilog_mcp_server.database.sqlite_backend',
    'verilog_mcp_server.indexer',
    'verilog_mcp_server.indexer.builder',
    'verilog_mcp_server.indexer.module_extractor',
    'verilog_mcp_server.indexer.port_extractor',
    'verilog_mcp_server.indexer.signal_extractor',
    'verilog_mcp_server.indexer.instance_extractor',
    'verilog_mcp_server.indexer.verilog_parser',
    'verilog_mcp_server.indexer.project_scanner',
    'verilog_mcp_server.indexer.type_extractor',
    'verilog_mcp_server.indexer.package_extractor',
    'verilog_mcp_server.indexer.sva_extractor',
    'verilog_mcp_server.indexer.macro_extractor',
    'verilog_mcp_server.indexer.filelist_parser',
    'verilog_mcp_server.indexer.pyslang_parser',
    'verilog_mcp_server.indexer.pyslang_extractor',
    'verilog_mcp_server.tools',
    'verilog_mcp_server.tools.level1_search',
    'verilog_mcp_server.tools.level2_relation',
    'verilog_mcp_server.tools.level3_analysis',
    'verilog_mcp_server.tools.visualize',
    'verilog_mcp_server.tools.elab_tools',
    'verilog_mcp_server.tools.yosys_tools',
    'verilog_mcp_server.eda',
    'verilog_mcp_server.eda.base_adapter',
    'verilog_mcp_server.eda.cache',
    'verilog_mcp_server.eda.yosys_adapter',
    'verilog_mcp_server.analysis',
    'verilog_mcp_server.analysis.hierarchy',
    'verilog_mcp_server.analysis.dataflow',
    'verilog_mcp_server.analysis.fan_in',
    'verilog_mcp_server.analysis.fan_out',
    'verilog_mcp_server.analysis.cross_ref',
    'verilog_mcp_server.analysis.fsm_detector',
    'verilog_mcp_server.analysis.clock_analyzer',
    'verilog_mcp_server.analysis.always_classify',
    'verilog_mcp_server.analysis.clock_tree',
    'verilog_mcp_server.analysis.signal_classifier',
    'verilog_mcp_server.analysis.expr_walker',
    'verilog_mcp_server.analysis.visualizer',
    'verilog_mcp_server.templates',
]
# collect_all for mcp ensures all submodules (fastmcp.tools, fastmcp.utilities, shared, etc.) are bundled
tmp_ret = collect_all('mcp')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('tree_sitter_language_pack')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('pyslang')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
# collect_all for pyosys (libyosys.so + yosys-abc + share/)
try:
    tmp_ret = collect_all('pyosys')
    datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
except Exception:
    pass  # pyosys 未安装时跳过

# pyosys/libyosys.so 的外部依赖不在包内，且 CentOS 8 系统库版本过低
# （无 boost_python312、libstdc++ 仅到 GLIBCXX_3.4.25），需从 conda 环境显式收集。
_pyosys_deps = [
    'libboost_python312.so.1.85.0',
    'libboost_system.so.1.85.0',
    'libboost_filesystem.so.1.85.0',
    'libstdc++.so.6',
]
for _lib in _pyosys_deps:
    _path = os.path.join(sys.prefix, 'lib', _lib)
    if os.path.exists(_path):
        binaries.append((_path, '.'))


a = Analysis(
    ['verilog_mcp_server/__main__.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=['scripts/tree_sitter_cache_hook.py'],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='verilog-mcp-server',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
