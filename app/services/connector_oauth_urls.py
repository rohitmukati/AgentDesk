"""Small URL helpers shared by the connector directory and OAuth code."""
from __future__ import annotations

from app.services.mcp_oauth import canonical_resource


def same_server(a: str, b: str) -> bool:
    return canonical_resource(a) == canonical_resource(b)
