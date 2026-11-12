"""pytest 根 conftest：只负责 sys.path 引导。

应用级 fixtures（app / client / db）已按 v1.3.0 R1.5 收窄到各自的子目录：
- tests/mcp/conftest.py —— MCP 协议层（只注册 mcp_bp）
- tests/web/conftest.py  —— 页面层（app_full，注册全量 blueprint）
根目录不再提供同名 fixture，避免子目录语义覆盖父级。
"""
import os
import sys

# 把 apps/plw/ 加入 sys.path，让测试能直接 import modules.*
_SRC_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'apps', 'plw')
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)
