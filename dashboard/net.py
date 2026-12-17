"""Stdlib HTTP used by the MCP OAuth and Streamable HTTP clients.

Cloudflare rejects Python's default urllib user agent, so every request sends
the plugin user agent explicitly. Status codes are returned to the caller;
only transport failures raise.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Dict, Mapping, Optional
from urllib import error, request

from api_errors import AgentAnalyticsAPIError

USER_AGENT = 'AgentAnalyticsHermesPlugin/0.2 (+https://github.com/Agent-Analytics/agent-analytics-hermes-plugin)'
HttpOpener = Callable[[str, str, Dict[str, str], Optional[bytes], float], 'HttpResult']


class HttpResult:
    def __init__(self, status: int, headers: Mapping[str, str], body: bytes):
        self.status = int(status)
        self.headers = {str(key).lower(): value for key, value in dict(headers or {}).items()}
        self.body = body or b''

    def text(self) -> str:
        return self.body.decode('utf-8', errors='replace')

    def json(self) -> Any:
        if not self.body.strip():
            return {}
        parsed = json.loads(self.text())
        return parsed

    def header(self, name: str) -> Optional[str]:
        return self.headers.get(name.lower())


def http_request(
    method: str,
    url: str,
    *,
    headers: Optional[Dict[str, str]] = None,
    body: Optional[bytes] = None,
    timeout: float = 30,
    opener: Optional[HttpOpener] = None,
) -> HttpResult:
    merged = {
        'User-Agent': USER_AGENT,
        'Accept': 'application/json',
    }
    if headers:
        merged.update(headers)
    if opener is not None:
        result = opener(method, url, merged, body, timeout)
        if not isinstance(result, HttpResult):
            status, response_headers, response_body = result
            result = HttpResult(status, response_headers, response_body if isinstance(response_body, bytes) else str(response_body).encode('utf-8'))
        return result

    req = request.Request(url, data=body, headers=merged, method=method)
    try:
        with request.urlopen(req, timeout=timeout) as response:
            content_type = response.headers.get('Content-Type', '')
            payload = _read_response_body(response, content_type)
            return HttpResult(getattr(response, 'status', 200), {key: value for key, value in response.headers.items()}, payload)
    except error.HTTPError as exc:
        response_headers = {key: value for key, value in exc.headers.items()} if exc.headers else {}
        content_type = response_headers.get('Content-Type', response_headers.get('content-type', ''))
        payload = _read_response_body(exc, content_type) if exc.fp is not None else b''
        return HttpResult(exc.code, response_headers, payload)
    except error.URLError as exc:
        reason = getattr(exc, 'reason', exc)
        raise AgentAnalyticsAPIError(503, 'NETWORK', f'Could not reach Agent Analytics: {reason}') from exc


def _read_response_body(response: Any, content_type: str, max_bytes: int = 2_000_000) -> bytes:
    if 'text/event-stream' not in (content_type or '').lower():
        return response.read(max_bytes)
    buffer = bytearray()
    while len(buffer) < max_bytes:
        chunk = response.read(4096)
        if not chunk:
            break
        buffer.extend(chunk)
        if _sse_buffer_has_rpc_message(buffer.decode('utf-8', errors='replace')):
            break
    return bytes(buffer)


def _sse_buffer_has_rpc_message(text: str) -> bool:
    # Imported lazily so net.py does not depend on the MCP parser at import time.
    from mcp_client import parse_sse_events

    for event in parse_sse_events(text):
        try:
            message = json.loads(event.get('data') or '')
        except json.JSONDecodeError:
            continue
        if isinstance(message, dict) and ('result' in message or 'error' in message or message.get('method')):
            return True
    return False
