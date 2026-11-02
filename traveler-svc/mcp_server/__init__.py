"""MCP 服务面（v1.5.0 P2 · R2.1/R2.2/R2.5；v1.5.1 P1 · D11 七 → 八）。

- server：Streamable HTTP 传输（POST/GET/DELETE /mcp）+ service.json
- tools：八个 traveler_* 工具（旧七个名字定死 + traveler_propose）
- groups：状态驱动的渐进暴露（core/run/inspect）
"""
from mcp_server.server import mcp_bp, write_service_json  # noqa: F401
