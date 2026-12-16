"""MCP admin endpoints (PRD V1.1 section 11.3). TODO (Day 2).

Admin-only: require the minimal admin auth before exposing any of
these beyond the local network. Never return secrets or tokens.
"""

from fastapi import APIRouter

router = APIRouter(prefix="/admin/mcp", tags=["admin-mcp"])

# TODO (Day 2): GET /admin/mcp/servers, GET /admin/mcp/tools,
# POST /admin/mcp/servers/{id}/health-check,
# POST /admin/mcp/tools/{tool}/test.
