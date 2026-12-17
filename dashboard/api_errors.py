"""Upstream failures shared by the OAuth client, the MCP client, and the plugin API."""

from __future__ import annotations

from typing import Any, Dict, Optional


class AgentAnalyticsAPIError(RuntimeError):
    """An upstream API failure with its machine-readable response details."""

    def __init__(self, status_code: int, error_code: Optional[str], message: str, payload: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code
        self.payload = payload or {}
