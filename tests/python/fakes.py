"""Scripted Agent Analytics OAuth and MCP responses for unit tests."""

from __future__ import annotations

import json
from urllib.parse import parse_qs, urlparse


RESOURCE_METADATA = {
    'resource': 'https://mcp.agentanalytics.sh/mcp',
    'authorization_servers': ['https://mcp.agentanalytics.sh'],
    'scopes_supported': ['account:read', 'projects:read', 'analytics:read'],
    'bearer_methods_supported': ['header'],
}

AUTHORIZATION_METADATA = {
    'issuer': 'https://mcp.agentanalytics.sh',
    'authorization_endpoint': 'https://mcp.agentanalytics.sh/authorize',
    'token_endpoint': 'https://mcp.agentanalytics.sh/token',
    'registration_endpoint': 'https://mcp.agentanalytics.sh/register',
    'scopes_supported': RESOURCE_METADATA['scopes_supported'],
    'response_types_supported': ['code'],
    'grant_types_supported': ['authorization_code', 'refresh_token'],
    'code_challenge_methods_supported': ['S256'],
    'token_endpoint_auth_methods_supported': ['none'],
}


def json_response(payload, status=200, headers=None):
    merged = {'Content-Type': 'application/json'}
    if headers:
        merged.update(headers)
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode('utf-8')
    return status, merged, body


def tool_result(tool_type, data, *, error=False):
    if error:
        envelope = data
    else:
        envelope = {'type': tool_type, 'data': data}
    return {
        'content': [{'type': 'text', 'text': json.dumps(envelope)}],
        'structuredContent': envelope,
        'isError': error,
    }


class FakeAgentAnalytics:
    """Opener that serves discovery, registration, tokens, and Streamable HTTP JSON-RPC."""

    def __init__(self):
        self.calls = []
        self.client_id = 'client_hermes'
        self.tokens = {
            'access_token': 'access_1',
            'refresh_token': 'refresh_1',
            'expires_in': 3600,
            'token_type': 'Bearer',
            'scope': 'account:read projects:read analytics:read',
        }
        self.refresh_tokens = None
        self.token_error = None
        self.tool_results = {}
        self.tool_calls = []
        self.session_id = 'sess_1'
        self.unauthorized_once = False
        self.expire_session_once = False
        self._unauthorized_used = False
        self._session_expired = False
        self.sse_tools = set()

    def enqueue(self, name, data, tool_type=None, *, error=False):
        result = tool_result(tool_type or name, data, error=error)
        self.tool_results.setdefault(name, []).append(result)
        return self

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append({
            'method': method,
            'url': url,
            'headers': dict(headers or {}),
            'body': body,
        })
        parsed = urlparse(url)
        if parsed.path == '/mcp' and method == 'GET':
            return json_response(b'', 401, {
                'WWW-Authenticate': 'Bearer realm="OAuth", resource_metadata="https://mcp.agentanalytics.sh/.well-known/oauth-protected-resource/mcp"',
                'Content-Type': 'application/json',
            })
        if parsed.path == '/.well-known/oauth-protected-resource/mcp':
            return json_response(RESOURCE_METADATA)
        if parsed.path == '/.well-known/oauth-authorization-server':
            return json_response(AUTHORIZATION_METADATA)
        if parsed.path == '/register' and method == 'POST':
            requested = json.loads(body.decode('utf-8'))
            return json_response({
                'client_id': self.client_id,
                'redirect_uris': requested['redirect_uris'],
                'token_endpoint_auth_method': 'none',
            }, 201)
        if parsed.path == '/token' and method == 'POST':
            if self.token_error:
                return json_response(self.token_error, 400)
            form = parse_qs(body.decode('utf-8'))
            token = dict(self.refresh_tokens or self.tokens) if form.get('grant_type', [''])[0] == 'refresh_token' else dict(self.tokens)
            return json_response(token)
        if parsed.path == '/mcp' and method == 'POST':
            return self._mcp(json.loads(body.decode('utf-8')), headers)
        raise AssertionError(f'unexpected {method} {url}')

    def _mcp(self, payload, headers):
        if self.unauthorized_once and not self._unauthorized_used:
            self._unauthorized_used = True
            return json_response({'error': 'invalid_token'}, 401, {'WWW-Authenticate': 'Bearer error="invalid_token"'})
        method = payload.get('method')
        header = {'Content-Type': 'application/json', 'Mcp-Session-Id': self.session_id}
        if method == 'initialize':
            message = {
                'jsonrpc': '2.0',
                'id': payload['id'],
                'result': {
                    'protocolVersion': '2025-06-18',
                    'capabilities': {},
                    'serverInfo': {'name': 'agent-analytics', 'version': '1'},
                },
            }
            return json_response(message, 200, header)
        if method == 'notifications/initialized':
            return 202, header, b''
        if method == 'tools/call':
            name = payload['params']['name']
            self.tool_calls.append(payload['params'])
            if self.expire_session_once and not self._session_expired:
                self._session_expired = True
                return json_response({'error': 'session_expired'}, 404, header)
            queued = self.tool_results.get(name) or []
            if not queued:
                raise AssertionError(f'no queued MCP result for {name}')
            result = queued.pop(0)
            message = {'jsonrpc': '2.0', 'id': payload['id'], 'result': result}
            if name in self.sse_tools:
                encoded = json.dumps(message)
                sse = f'event: message\ndata: {encoded}\n\n'.encode('utf-8')
                return 200, {'Content-Type': 'text/event-stream', 'Mcp-Session-Id': self.session_id}, sse
            return json_response(message, 200, header)
        raise AssertionError(f'unexpected MCP method {method}')

    def paths(self):
        return [urlparse(call['url']).path for call in self.calls]
