"""MCP 服务面（v1.5.0 P2 · R2.1/R2.2/R2.5）。

- server：Streamable HTTP 传输（POST/GET/DELETE /mcp）+ service.json
- tools：七个 traveler_* 工具（D10 名字定死）
- groups：状态驱动的渐进暴露（core/run/inspect）
"""
from mcp_server.server import mcp_bp, write_service_json  # noqa: F401
