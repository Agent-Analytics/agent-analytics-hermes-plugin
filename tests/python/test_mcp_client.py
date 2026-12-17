import json
import pathlib
import sys
import unittest

DASHBOARD = pathlib.Path(__file__).resolve().parents[2] / 'dashboard'
sys.path.insert(0, str(DASHBOARD))

from api_errors import AgentAnalyticsAPIError
from mcp_client import McpClient, parse_sse_events, parse_tool_result
from net import _read_response_body


class SseParserTests(unittest.TestCase):
    def test_parse_sse_events_joins_data_and_ignores_comments_and_partial_tail(self):
        text = ': keepalive\n\nevent: message\ndata: {"jsonrpc":"2.0",\ndata: "id":1}\n\ndata: trailing'
        events = parse_sse_events(text)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['event'], 'message')
        self.assertEqual(events[0]['data'], '{"jsonrpc":"2.0",\n"id":1}')

    def test_incremental_sse_read_stops_once_a_json_rpc_result_arrives(self):
        message = json.dumps({'jsonrpc': '2.0', 'id': 2, 'result': {'ok': True}})
        first = f'event: message\ndata: {message}\n\n'.encode('utf-8')
        extra = b'event: message\ndata: {"jsonrpc":"2.0","method":"notifications/ping"}\n\n'

        class Stream:
            def __init__(self):
                self.chunks = [first, extra]
                self.reads = 0

            def read(self, _size=None):
                self.reads += 1
                if not self.chunks:
                    return b''
                return self.chunks.pop(0)

        stream = Stream()
        body = _read_response_body(stream, 'text/event-stream')
        self.assertIn(b'"ok": true', body)
        self.assertEqual(stream.reads, 1)
        self.assertEqual(stream.chunks, [extra])


class StreamableHttpTests(unittest.TestCase):
    def test_initialize_session_header_and_json_tool_call(self):
        calls = []

        def opener(method, url, headers, body, timeout):
            payload = json.loads(body.decode('utf-8'))
            calls.append((payload['method'], headers))
            if payload['method'] == 'initialize':
                message = {'jsonrpc': '2.0', 'id': payload['id'], 'result': {'protocolVersion': '2025-06-18', 'capabilities': {}}}
                return 200, {'Content-Type': 'application/json', 'Mcp-Session-Id': 'sess_json'}, json.dumps(message).encode()
            if payload['method'] == 'notifications/initialized':
                return 202, {'Mcp-Session-Id': 'sess_json'}, b''
            message = {
                'jsonrpc': '2.0',
                'id': payload['id'],
                'result': {
                    'content': [{'type': 'text', 'text': json.dumps({'type': 'list_projects', 'data': {'projects': [{'id': 'p1', 'name': 'docs'}]}})}],
                    'isError': False,
                },
            }
            return 200, {'Content-Type': 'application/json', 'Mcp-Session-Id': 'sess_json'}, json.dumps(message).encode()

        client = McpClient('https://mcp.agentanalytics.sh/mcp', 'access_1', opener=opener)
        projects = client.call_tool('list_projects', {})
        self.assertEqual(projects['projects'][0]['name'], 'docs')
        self.assertEqual(client.session_id, 'sess_json')
        self.assertEqual([call[0] for call in calls], ['initialize', 'notifications/initialized', 'tools/call'])
        self.assertEqual(calls[0][1]['MCP-Protocol-Version'], '2025-06-18')
        self.assertNotIn('Mcp-Session-Id', calls[0][1])
        self.assertEqual(calls[1][1]['Mcp-Session-Id'], 'sess_json')
        self.assertEqual(calls[2][1]['Authorization'], 'Bearer access_1')
        self.assertIn('text/event-stream', calls[2][1]['Accept'])

    def test_tools_call_accepts_text_event_stream(self):
        def opener(method, url, headers, body, timeout):
            payload = json.loads(body.decode('utf-8'))
            if payload['method'] == 'initialize':
                message = {'jsonrpc': '2.0', 'id': payload['id'], 'result': {'protocolVersion': '2025-06-18'}}
                return 200, {'Content-Type': 'application/json', 'Mcp-Session-Id': 'sess_sse'}, json.dumps(message).encode()
            if payload['method'] == 'notifications/initialized':
                return 202, {}, b''
            message = {
                'jsonrpc': '2.0',
                'id': payload['id'],
                'result': {
                    'structuredContent': {
                        'type': 'analytics_pages',
                        'data': {'entry_pages': [{'page': '/docs', 'sessions': 3}]},
                    },
                    'isError': False,
                },
            }
            sse = f'event: message\ndata: {json.dumps(message)}\n\n'.encode('utf-8')
            return 200, {'Content-Type': 'text/event-stream', 'Mcp-Session-Id': 'sess_sse'}, sse

        client = McpClient('https://mcp.agentanalytics.sh/mcp', 'access_1', opener=opener)
        pages = client.call_tool('analytics_pages', {'project': 'docs', 'type': 'entry', 'limit': 10})
        self.assertEqual(pages['entry_pages'][0]['sessions'], 3)

    def test_pro_required_assertion(self):
        with self.assertRaises(AgentAnalyticsAPIError) as raised:
            parse_tool_result({
                'isError': True,
                'content': [{'type': 'text', 'text': json.dumps({'error': 'PRO_REQUIRED', 'message': 'Viewing page analytics requires Pro access.'})}],
            })
        self.assertEqual(raised.exception.status_code, 403)
        self.assertEqual(raised.exception.error_code, 'PRO_REQUIRED')

    def test_unauthorized_and_session_expiry_are_distinct(self):
        from mcp_client import McpSessionExpired, McpUnauthorized

        def unauthorized(method, url, headers, body, timeout):
            return 401, {'WWW-Authenticate': 'Bearer error="invalid_token"'}, b''

        client = McpClient('https://mcp.agentanalytics.sh/mcp', 'expired', opener=unauthorized)
        with self.assertRaises(McpUnauthorized):
            client.call_tool('list_projects', {})

        def expired(method, url, headers, body, timeout):
            payload = json.loads(body.decode('utf-8'))
            if payload['method'] == 'initialize':
                message = {'jsonrpc': '2.0', 'id': payload['id'], 'result': {'protocolVersion': '2025-06-18'}}
                return 200, {'Content-Type': 'application/json', 'Mcp-Session-Id': 'gone'}, json.dumps(message).encode()
            if payload['method'] == 'notifications/initialized':
                return 202, {'Mcp-Session-Id': 'gone'}, b''
            return 404, {'Mcp-Session-Id': 'gone', 'Content-Type': 'application/json'}, b''

        client = McpClient('https://mcp.agentanalytics.sh/mcp', 'access', opener=expired)
        with self.assertRaises(McpSessionExpired):
            client.call_tool('list_projects', {})
        self.assertFalse(client.initialized)
        self.assertIsNone(client.session_id)


if __name__ == '__main__':
    unittest.main()
