"""Read-only stdio MCP server exposing exactly 5 canonical Dahri inspection tools."""

from dahri_core.mcp.server import (
    CANONICAL_MCP_TOOL_NAMES,
    ReadOnlyMcpService,
    create_mcp_server,
)

__all__ = [
    "CANONICAL_MCP_TOOL_NAMES",
    "ReadOnlyMcpService",
    "create_mcp_server",
]
