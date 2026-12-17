"""Streamable HTTP JSON-RPC client for the Agent Analytics MCP server.

The client speaks initialize, notifications/initialized, and tools/call. It
accepts both application/json and text/event-stream responses and keeps the
Mcp-Session-Id the server assigns.
"""

from __future__ import annotations

import json
from typing import Any, Dict, Optional

from api_errors import AgentAnalyticsAPIError
from net import HttpOpener, HttpResult, http_request

PROTOCOL_VERSION = '2025-06-18'
CLIENT_INFO = {'name': 'agent-analytics-hermes-plugin', 'version': '0.2.0'}


class McpUnauthorized(AgentAnalyticsAPIError):
    def __init__(self, payload: Optional[Dict[str, Any]] = None):
        super().__init__(401, 'AUTH_REQUIRED', 'MCP authentication required.', payload)


class McpSessionExpired(AgentAnalyticsAPIError):
    def __init__(self):
        super().__init__(404, 'SESSION_EXPIRED', 'MCP session expired.')


def parse_sse_events(text: str) -> list[Dict[str, str]]:
    """Parse complete SSE events. A trailing event without a blank line is ignored."""
    events = []
    current_event = 'message'
    data_lines: list[str] = []

    def flush() -> None:
        nonlocal current_event, data_lines
        if data_lines:
            events.append({'event': current_event or 'message', 'data': '\n'.join(data_lines)})
        current_event = 'message'
        data_lines = []

    for line in text.splitlines():
        if line == '':
            flush()
            continue
        if line.startswith(':'):
            continue
        if line.startswith('event:'):
            current_event = line[6:].strip() or 'message'
            continue
        if line.startswith('data:'):
            data_lines.append(line[5:].lstrip(' '))
    return events


def parse_tool_result(result: Dict[str, Any]) -> Any:
    """Unwrap a tools/call result into the tool's JSON data object."""
    if not isinstance(result, dict):
        raise AgentAnalyticsAPIError(502, 'BAD_MCP_RESULT', 'MCP tool result was not an object.')
    payload = result.get('structuredContent')
    if payload is None:
        payload = _payload_from_content(result.get('content'))
    if isinstance(payload, dict) and payload.get('type') and isinstance(payload.get('data'), dict):
        data = payload['data']
        if result.get('isError') or isinstance(data.get('error'), str):
            raise error_from_payload(data if isinstance(data.get('error'), str) else payload)
        return data
    if result.get('isError') or _is_error_payload(payload):
        raise error_from_payload(payload if isinstance(payload, dict) else {'message': _text_payload(payload)})
    return payload


def error_from_payload(payload: Dict[str, Any]) -> AgentAnalyticsAPIError:
    code = payload.get('error') if isinstance(payload.get('error'), str) else None
    message = payload.get('message') or payload.get('error_description') or code or 'MCP tool call failed.'
    status = _status_for_code(code, payload.get('status'))
    return AgentAnalyticsAPIError(status, code, str(message), payload)


class McpClient:
    def __init__(
        self,
        endpoint: str,
        access_token: str,
        *,
        session_id: Optional[str] = None,
        opener: Optional[HttpOpener] = None,
        protocol_version: str = PROTOCOL_VERSION,
    ):
        self.endpoint = endpoint
        self.access_token = access_token
        self.session_id = session_id
        self.opener = opener
        self.protocol_version = protocol_version
        self.initialized = False
        self._rpc_id = 0

    def call_tool(self, name: str, arguments: Optional[Dict[str, Any]] = None) -> Any:
        self.ensure_initialized()
        message = self._post({
            'jsonrpc': '2.0',
            'id': self._next_id(),
            'method': 'tools/call',
            'params': {
                'name': name,
                'arguments': arguments or {},
            },
        })
        if not isinstance(message, dict) or 'result' not in message:
            raise AgentAnalyticsAPIError(502, 'BAD_MCP_RESULT', f'MCP tool {name} did not return a result.', message if isinstance(message, dict) else {})
        return parse_tool_result(message['result'])

    def ensure_initialized(self) -> None:
        if self.initialized:
            return
        self._post({
            'jsonrpc': '2.0',
            'id': self._next_id(),
            'method': 'initialize',
            'params': {
                'protocolVersion': self.protocol_version,
                'capabilities': {},
                'clientInfo': dict(CLIENT_INFO),
            },
        })
        self.initialized = True
        self._post({
            'jsonrpc': '2.0',
            'method': 'notifications/initialized',
        }, allow_empty=True)

    def _next_id(self) -> int:
        self._rpc_id += 1
        return self._rpc_id

    def _post(self, payload: Dict[str, Any], *, allow_empty: bool = False) -> Optional[Dict[str, Any]]:
        headers = {
            'Content-Type': 'application/json',
            'Accept': 'application/json, text/event-stream',
            'Authorization': f'Bearer {self.access_token}',
            'MCP-Protocol-Version': self.protocol_version,
        }
        if self.session_id:
            headers['Mcp-Session-Id'] = self.session_id
        result = http_request(
            'POST',
            self.endpoint,
            headers=headers,
            body=json.dumps(payload).encode('utf-8'),
            opener=self.opener,
        )
        session_id = result.header('mcp-session-id')
        if session_id:
            self.session_id = session_id
        if result.status == 401:
            raise McpUnauthorized(_safe_json(result))
        if result.status == 404 and self.session_id:
            self.initialized = False
            self.session_id = None
            raise McpSessionExpired()
        if result.status >= 400:
            body = _safe_json(result)
            message = body.get('message') or body.get('error') or f'HTTP {result.status}'
            code = body.get('error') if isinstance(body.get('error'), str) else None
            raise AgentAnalyticsAPIError(result.status, code, str(message), body)
        if allow_empty and not result.body.strip():
            return None
        message = _decode_rpc(result)
        if message is None and allow_empty:
            return None
        if isinstance(message, dict) and message.get('error'):
            error_body = message['error'] if isinstance(message['error'], dict) else {'message': str(message['error'])}
            raise AgentAnalyticsAPIError(
                502,
                str(error_body.get('code') or 'MCP_RPC_ERROR'),
                str(error_body.get('message') or 'MCP request failed.'),
                error_body,
            )
        return message


def _decode_rpc(result: HttpResult) -> Optional[Dict[str, Any]]:
    content_type = (result.header('content-type') or '').lower()
    if 'text/event-stream' in content_type:
        messages = []
        for event in parse_sse_events(result.text()):
            try:
                parsed = json.loads(event.get('data') or '')
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                messages.append(parsed)
        for message in messages:
            if 'result' in message or 'error' in message:
                return message
        return messages[-1] if messages else None
    if not result.body.strip():
        return None
    try:
        parsed = result.json()
    except Exception as exc:
        raise AgentAnalyticsAPIError(502, 'BAD_MCP_RESULT', 'MCP response was not valid JSON.') from exc
    if not isinstance(parsed, dict):
        raise AgentAnalyticsAPIError(502, 'BAD_MCP_RESULT', 'MCP response was not a JSON object.')
    return parsed


def _payload_from_content(content: Any) -> Any:
    texts = []
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and item.get('type') == 'text':
                texts.append(str(item.get('text') or ''))
    blob = '\n'.join(part for part in texts if part).strip()
    if not blob:
        return {}
    try:
        return json.loads(blob)
    except json.JSONDecodeError:
        start = blob.find('{')
        end = blob.rfind('}')
        if start >= 0 and end > start:
            try:
                return json.loads(blob[start:end + 1])
            except json.JSONDecodeError:
                return {'text': blob}
        return {'text': blob}


def _is_error_payload(payload: Any) -> bool:
    return isinstance(payload, dict) and isinstance(payload.get('error'), str) and not payload.get('type')


def _text_payload(payload: Any) -> str:
    if isinstance(payload, dict):
        return str(payload.get('message') or payload.get('text') or payload)
    return str(payload)


def _status_for_code(code: Optional[str], explicit: Any) -> int:
    if isinstance(explicit, int) and explicit >= 400:
        return explicit
    if code == 'PRO_REQUIRED':
        return 403
    if code in {'AUTH_REQUIRED', 'UNAUTHORIZED', 'invalid_token'}:
        return 401
    if code in {'FORBIDDEN', 'FORBIDDEN_SCOPE'}:
        return 403
    if code in {'RATE_LIMITED', 'QUOTA_EXCEEDED'}:
        return 429
    return 400


def _safe_json(result: HttpResult) -> Dict[str, Any]:
    try:
        payload = result.json()
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}
