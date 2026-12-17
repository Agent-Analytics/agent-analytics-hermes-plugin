import asyncio
import importlib.util
import json
import os
import pathlib
import sys
import unittest
from datetime import datetime, timezone
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlparse
from urllib.request import urlopen

DASHBOARD = pathlib.Path(__file__).resolve().parents[2] / 'dashboard'
sys.path.insert(0, str(DASHBOARD))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from fakes import FakeAgentAnalytics

MODULE_PATH = pathlib.Path(__file__).resolve().parents[2] / 'dashboard' / 'plugin_api.py'
spec = importlib.util.spec_from_file_location('plugin_api', MODULE_PATH)
plugin_api = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plugin_api)

FIXED_NOW = 1_700_000_000.0
REDIRECT = 'http://127.0.0.1:8734/callback'


def _backend(state_path, fake, *, mode='callback', now=None):
    def callback():
        return (REDIRECT, mode)

    return plugin_api.AgentAnalyticsBackend(
        state_path=state_path,
        opener=fake,
        callback_opener=callback,
        now=now or (lambda: FIXED_NOW),
    )


def _connected_state(*, access='old_access', refresh='old_refresh', expires=None):
    return {
        'auth': {
            'status': 'connected',
            'connected': True,
            'authScheme': 'mcp_oauth',
            'accessToken': access,
            'refreshToken': refresh,
            'accessExpiresAt': FIXED_NOW + 3600 if expires is None else expires,
            'oauth': {
                'clientId': 'client_hermes',
                'clientSecret': None,
                'tokenEndpoint': 'https://mcp.agentanalytics.sh/token',
                'authorizationEndpoint': 'https://mcp.agentanalytics.sh/authorize',
                'resource': 'https://mcp.agentanalytics.sh/mcp',
                'redirectUris': [REDIRECT],
            },
            'pendingAuthRequest': None,
            'accountSummary': {'email': None, 'level': 'admin'},
            'tier': 'pro',
        },
        'selectedProject': None,
    }


def _today():
    return datetime.now(timezone.utc).date().isoformat()


class PluginApiTests(unittest.TestCase):
    def test_default_state_path_uses_hermes_home(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            os.environ['HERMES_HOME'] = tmp
            path = plugin_api.default_state_path()
            self.assertEqual(path, pathlib.Path(tmp) / 'state' / 'agent-analytics-hermes-plugin.json')

    def test_legacy_agent_session_prompts_for_mcp_login_without_calling_network(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            state_path = pathlib.Path(tmp) / 'state.json'
            state_path.write_text(json.dumps({
                'auth': {
                    'status': 'connected',
                    'accessToken': 'aas_token_old',
                    'refreshToken': 'aar_token_old',
                    'accountSummary': {'email': 'owner@example.com'},
                    'pendingAuthRequest': {
                        'authRequestId': 'req_123',
                        'pollToken': 'aap_123',
                        'completionMode': 'poll',
                    },
                },
                'selectedProject': {'id': 'proj_1', 'name': 'docs'},
            }))

            def opener(*_args, **_kwargs):
                raise AssertionError('legacy sessions must not call the retired API')

            backend = _backend(state_path, opener)
            status = backend.get_status()
            self.assertFalse(status['auth']['connected'])
            self.assertEqual(status['auth']['status'], 'signed_out')
            self.assertTrue(status['auth']['migrationRequired'])
            self.assertIn('retired', status['auth']['lastError'])
            self.assertIn('MCP', status['auth']['lastError'])
            saved = json.loads(state_path.read_text())
            self.assertIsNone(saved['auth']['accessToken'])
            self.assertIsNone(saved['auth']['refreshToken'])
            self.assertIsNone(saved['auth']['pendingAuthRequest'])
            self.assertEqual(saved['selectedProject']['name'], 'docs')

    def test_start_auth_registers_pkce_and_hides_the_verifier(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            state_path = pathlib.Path(tmp) / 'state.json'
            fake = FakeAgentAnalytics()
            backend = _backend(state_path, fake)
            status = backend.start_auth()
            pending = status['auth']['pendingAuthRequest']
            self.assertEqual(status['auth']['status'], 'pending')
            self.assertEqual(pending['completionMode'], 'callback')
            self.assertNotIn('codeVerifier', pending)
            self.assertNotIn('clientSecret', pending)
            self.assertTrue(pending['authorizeUrl'].startswith('https://mcp.agentanalytics.sh/authorize?'))
            saved = json.loads(state_path.read_text())
            verifier = saved['auth']['pendingAuthRequest']['codeVerifier']
            query = parse_qs(urlparse(pending['authorizeUrl']).query)
            import base64
            import hashlib
            challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode('ascii')).digest()).decode('ascii').rstrip('=')
            self.assertEqual(query['code_challenge'], [challenge])
            self.assertEqual(query['code_challenge_method'], ['S256'])
            self.assertEqual(query['resource'], ['https://mcp.agentanalytics.sh/mcp'])
            self.assertEqual(query['client_id'], ['client_hermes'])
            self.assertNotIn('/agent-sessions/start', ''.join(fake.paths()))
            self.assertIn('/register', fake.paths())
            registration = json.loads(next(call['body'] for call in fake.calls if call['url'].endswith('/register')))
            self.assertEqual(registration['token_endpoint_auth_method'], 'none')
            self.assertEqual(registration['redirect_uris'], [REDIRECT])

    def test_code_mode_is_used_when_the_loopback_callback_cannot_bind(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            fake = FakeAgentAnalytics()
            backend = _backend(pathlib.Path(tmp) / 'state.json', fake, mode='code')
            status = backend.start_auth()
            pending = status['auth']['pendingAuthRequest']
            self.assertEqual(pending['completionMode'], 'code')
            self.assertIn('paste', pending['instructions'].lower())
            self.assertIn('code=', pending['instructions'])

    def test_poll_waits_without_calling_the_retired_poll_endpoint(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            state_path = pathlib.Path(tmp) / 'state.json'
            fake = FakeAgentAnalytics()
            backend = _backend(state_path, fake)
            backend.start_auth()
            before = len(fake.calls)
            status = backend.poll_auth()
            self.assertEqual(status['auth']['status'], 'pending')
            self.assertEqual(len(fake.calls), before)
            self.assertNotIn('/agent-sessions/poll', ''.join(fake.paths()))

    def test_pasted_callback_url_exchanges_code_and_lists_projects(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            state_path = pathlib.Path(tmp) / 'state.json'
            fake = FakeAgentAnalytics()
            fake.enqueue('session_info', {'level': 'admin', 'project': None, 'scopes': ['analytics:read']})
            fake.enqueue('get_agent_analytics_usage_limits', {'tier': 'pro', 'usage': {'total_reads_this_month': 4}, 'limits': {}})
            fake.enqueue('list_projects', {'projects': [{'id': 'proj_1', 'name': 'docs', 'allowed_origins': 'https://docs.agentanalytics.sh'}], 'tier': 'pro'})
            backend = _backend(state_path, fake)
            started = backend.start_auth()
            verifier = json.loads(state_path.read_text())['auth']['pendingAuthRequest']['codeVerifier']
            oauth_state = started['auth']['pendingAuthRequest']['authRequestId']
            status = backend.submit_authorization_code(
                f'{REDIRECT}?code=splendid&state={oauth_state}',
            )
            self.assertTrue(status['auth']['connected'])
            self.assertEqual(status['auth']['tier'], 'pro')
            self.assertEqual(status['auth']['accountSummary']['level'], 'admin')
            self.assertEqual(status['projects'][0]['name'], 'docs')
            self.assertIsNone(status['auth']['pendingAuthRequest'])
            token_call = next(call for call in fake.calls if call['url'].endswith('/token'))
            form = parse_qs(token_call['body'].decode('utf-8'))
            saved_verifier = json.loads(state_path.read_text())
            self.assertEqual(form['grant_type'], ['authorization_code'])
            self.assertEqual(form['code'], ['splendid'])
            self.assertEqual(form['code_verifier'], [verifier])
            self.assertEqual(form['resource'], ['https://mcp.agentanalytics.sh/mcp'])
            self.assertIsNone(saved_verifier['auth']['pendingAuthRequest'])
            self.assertEqual(saved_verifier['auth']['authScheme'], 'mcp_oauth')
            self.assertEqual(saved_verifier['auth']['refreshToken'], 'refresh_1')
            self.assertEqual([call['name'] for call in fake.tool_calls], [
                'session_info',
                'get_agent_analytics_usage_limits',
                'list_projects',
            ])

    def test_state_mismatch_rejects_the_callback(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            fake = FakeAgentAnalytics()
            backend = _backend(pathlib.Path(tmp) / 'state.json', fake)
            backend.start_auth()
            with self.assertRaises(RuntimeError) as raised:
                backend.submit_authorization_code(f'{REDIRECT}?code=nope&state=other')
            self.assertEqual(str(raised.exception), 'Unknown auth request')
            self.assertNotIn('/token', ''.join(fake.paths()))

    def test_missing_and_empty_state_are_rejected_before_token_exchange(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            state_path = pathlib.Path(tmp) / 'state.json'
            fake = FakeAgentAnalytics()
            backend = _backend(state_path, fake)
            started = backend.start_auth()
            oauth_state = started['auth']['pendingAuthRequest']['authRequestId']
            attempts = [
                lambda: backend.complete_oauth_code('nope', ''),
                lambda: backend.complete_oauth_code('nope', '   '),
                lambda: backend.submit_authorization_code(f'{REDIRECT}?code=nope'),
                lambda: backend.submit_authorization_code(f'{REDIRECT}?code=nope&state='),
                lambda: backend.submit_authorization_code(f'{REDIRECT}?code=nope&state=%20'),
                lambda: backend.submit_authorization_code('nope', ' '),
            ]
            for attempt in attempts:
                with self.assertRaises(RuntimeError) as raised:
                    attempt()
                self.assertEqual(str(raised.exception), plugin_api.MISSING_OAUTH_STATE_MESSAGE)
            self.assertNotIn('/token', ''.join(fake.paths()))
            saved = json.loads(state_path.read_text())
            self.assertEqual(saved['auth']['pendingAuthRequest']['authRequestId'], oauth_state)

    def test_auth_routes_reject_missing_and_empty_state(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            fake = FakeAgentAnalytics()
            backend = _backend(pathlib.Path(tmp) / 'state.json', fake)
            backend.start_auth()
            original = plugin_api.backend
            plugin_api.backend = backend
            try:
                with self.assertRaises(plugin_api.HTTPException) as exchange_missing:
                    asyncio.run(plugin_api.exchange_auth({'callback_url': f'{REDIRECT}?code=nope'}))
                with self.assertRaises(plugin_api.HTTPException) as exchange_empty:
                    asyncio.run(plugin_api.exchange_auth({'code': 'nope', 'state': ''}))
                callback = asyncio.run(plugin_api.auth_callback(code='nope', state=''))
                callback_blank = asyncio.run(plugin_api.auth_callback(code='nope', state='   '))
            finally:
                plugin_api.backend = original
            self.assertEqual(exchange_missing.exception.status_code, 400)
            self.assertEqual(exchange_missing.exception.detail, plugin_api.MISSING_OAUTH_STATE_MESSAGE)
            self.assertEqual(exchange_empty.exception.status_code, 400)
            self.assertEqual(exchange_empty.exception.detail, plugin_api.MISSING_OAUTH_STATE_MESSAGE)
            self.assertEqual(callback.status_code, 400)
            self.assertIn(plugin_api.MISSING_OAUTH_STATE_MESSAGE, callback.body.decode('utf-8'))
            self.assertEqual(callback_blank.status_code, 400)
            self.assertNotIn('/token', ''.join(fake.paths()))

    def test_expired_pending_callback_is_rejected_before_token_exchange(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            state_path = pathlib.Path(tmp) / 'state.json'
            state_path.write_text(json.dumps({
                'auth': {
                    'status': 'pending',
                    'connected': False,
                    'authScheme': None,
                    'pendingAuthRequest': {
                        'authRequestId': 'state_old',
                        'authorizeUrl': 'https://mcp.agentanalytics.sh/authorize?state=state_old',
                        'expiresAt': FIXED_NOW - 1,
                        'completionMode': 'callback',
                        'codeVerifier': 'verifier',
                        'redirectUri': REDIRECT,
                        'clientId': 'client_hermes',
                        'tokenEndpoint': 'https://mcp.agentanalytics.sh/token',
                        'resource': 'https://mcp.agentanalytics.sh/mcp',
                    },
                },
            }))
            fake = FakeAgentAnalytics()
            backend = _backend(state_path, fake)
            with self.assertRaises(RuntimeError) as raised:
                backend.complete_oauth_code('late-code', 'state_old')
            self.assertEqual(str(raised.exception), plugin_api.PENDING_EXPIRED_MESSAGE)
            self.assertNotIn('/token', ''.join(fake.paths()))
            saved = json.loads(state_path.read_text())
            self.assertIsNone(saved['auth']['pendingAuthRequest'])
            self.assertEqual(saved['auth']['lastError'], plugin_api.PENDING_EXPIRED_MESSAGE)

            state_path.write_text(json.dumps({
                'auth': {
                    'status': 'pending',
                    'connected': False,
                    'pendingAuthRequest': {
                        'authRequestId': 'state_old',
                        'expiresAt': FIXED_NOW - 5,
                        'codeVerifier': 'verifier',
                        'redirectUri': REDIRECT,
                        'clientId': 'client_hermes',
                        'tokenEndpoint': 'https://mcp.agentanalytics.sh/token',
                        'resource': 'https://mcp.agentanalytics.sh/mcp',
                    },
                },
            }))
            with self.assertRaises(RuntimeError) as exchange_raised:
                backend.submit_authorization_code(f'{REDIRECT}?code=late-code&state=state_old')
            self.assertEqual(str(exchange_raised.exception), plugin_api.PENDING_EXPIRED_MESSAGE)
            self.assertNotIn('/token', ''.join(fake.paths()))

    def test_refresh_rotates_tokens_before_an_expired_summary_read(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            state_path = pathlib.Path(tmp) / 'state.json'
            state_path.write_text(json.dumps(_connected_state(expires=FIXED_NOW - 30)))
            fake = FakeAgentAnalytics()
            fake.refresh_tokens = {
                'access_token': 'access_2',
                'refresh_token': 'refresh_2',
                'expires_in': 3600,
                'token_type': 'Bearer',
            }
            self._queue_summary(fake, pages_error=False)
            backend = _backend(state_path, fake)
            summary = backend.get_summary(days=7)
            saved = json.loads(state_path.read_text())
            self.assertEqual(saved['auth']['accessToken'], 'access_2')
            self.assertEqual(saved['auth']['refreshToken'], 'refresh_2')
            self.assertGreater(saved['auth']['accessExpiresAt'], FIXED_NOW)
            mcp_calls = [call for call in fake.calls if urlparse(call['url']).path == '/mcp' and call['method'] == 'POST']
            self.assertTrue(mcp_calls)
            self.assertEqual(mcp_calls[0]['headers']['Authorization'], 'Bearer access_2')
            self.assertEqual(summary['projects'][0]['stats']['totals']['total_events'], 12)
            self.assertEqual(summary['projects'][0]['stats']['sessions']['totalSessions'], 9)

    def test_unauthorized_tool_call_refreshes_once_then_retries(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            state_path = pathlib.Path(tmp) / 'state.json'
            state_path.write_text(json.dumps(_connected_state()))
            fake = FakeAgentAnalytics()
            fake.unauthorized_once = True
            fake.refresh_tokens = {
                'access_token': 'access_2',
                'refresh_token': 'refresh_2',
                'expires_in': 1200,
                'token_type': 'Bearer',
            }
            fake.enqueue('list_projects', {'projects': [{'id': 'proj_1', 'name': 'docs', 'allowed_origins': '*'}]})
            backend = _backend(state_path, fake)
            status = backend.get_status()
            self.assertTrue(status['auth']['connected'])
            self.assertEqual(status['projects'][0]['name'], 'docs')
            self.assertEqual(json.loads(state_path.read_text())['auth']['refreshToken'], 'refresh_2')
            self.assertEqual(sum(1 for path in fake.paths() if path == '/token'), 1)

    def test_invalid_refresh_grant_signs_the_user_out(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            state_path = pathlib.Path(tmp) / 'state.json'
            state_path.write_text(json.dumps(_connected_state(expires=FIXED_NOW - 5)))
            fake = FakeAgentAnalytics()
            fake.token_error = {'error': 'invalid_grant', 'error_description': 'refresh token revoked'}
            backend = _backend(state_path, fake)
            status = backend.get_status()
            self.assertFalse(status['auth']['connected'])
            self.assertIn('Sign in again', status['auth']['lastError'])
            self.assertNotIn('/mcp', ''.join(fake.paths()))

    def test_get_summary_maps_every_dashboard_section(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            state_path = pathlib.Path(tmp) / 'state.json'
            state_path.write_text(json.dumps(_connected_state()))
            fake = FakeAgentAnalytics()
            fake.sse_tools.add('analytics_insights')
            self._queue_summary(fake, pages_error=False, second_project=True)
            backend = _backend(state_path, fake)
            summary = backend.get_summary(days=7)
            self.assertEqual(summary['days'], 7)
            self.assertEqual(len(summary['projects']), 2)
            first = summary['projects'][0]
            self.assertEqual(first['selectedProject']['name'], 'docs')
            self.assertEqual(first['project']['project']['name'], 'docs')
            self.assertEqual(first['stats']['totals']['unique_users'], 4)
            self.assertEqual(first['stats']['events'][0]['event'], 'page_view')
            self.assertEqual(first['pages']['entry_pages'][0]['page'], '/docs')
            self.assertEqual(first['events']['events'][0]['count'], 12)
            self.assertEqual(first['insights']['metrics']['total_events']['current'], 12)
            self.assertEqual(first['insights']['trend'], 'growing')
            self.assertEqual(first['usage']['account']['tier'], 'pro')
            self.assertEqual(first['project']['usage_today']['event_count'], 3)
            self.assertIsNone(first['project']['usage_today']['read_count'])
            names = [call['name'] for call in fake.tool_calls]
            self.assertEqual(names[0], 'list_projects')
            self.assertEqual(names[1], 'get_agent_analytics_usage_limits')
            self.assertEqual(names[2:6], ['analytics_overview', 'analytics_pages', 'properties', 'analytics_insights'])
            self.assertEqual(names[6:10], ['analytics_overview', 'analytics_pages', 'properties', 'analytics_insights'])
            insights_call = next(call for call in fake.tool_calls if call['name'] == 'analytics_insights')
            self.assertEqual(insights_call['arguments']['period'], '7d')
            pages_call = next(call for call in fake.tool_calls if call['name'] == 'analytics_pages')
            self.assertEqual(pages_call['arguments'], {'project': 'docs', 'type': 'entry', 'limit': 10})

    def test_pro_required_sections_stay_empty_while_free_sections_remain(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            state_path = pathlib.Path(tmp) / 'state.json'
            state_path.write_text(json.dumps(_connected_state()))
            fake = FakeAgentAnalytics()
            fake.enqueue('list_projects', {'projects': [{'id': 'proj_free', 'name': 'trackersync', 'allowed_origins': []}], 'tier': 'free'})
            fake.enqueue('get_agent_analytics_usage_limits', {'tier': 'free', 'usage': {}, 'limits': {}})
            fake.enqueue('analytics_overview', {
                'totals': {'unique_users': 4, 'total_events': 12},
                'events': [{'event': 'page_view', 'count': 12}],
                'sessions': {'total_sessions': 6},
                'timeSeries': [],
            })
            fake.enqueue('analytics_pages', {'error': 'PRO_REQUIRED', 'message': 'Viewing page analytics requires Pro access.'}, error=True)
            fake.enqueue('properties', {'error': 'PRO_REQUIRED', 'message': 'Listing event properties requires Pro access.'}, error=True)
            fake.enqueue('analytics_insights', {'error': 'PRO_REQUIRED', 'message': 'Viewing traffic insights requires Pro access.'}, error=True)
            backend = _backend(state_path, fake)
            summary = backend.get_summary(days=7)
            project = summary['projects'][0]
            self.assertEqual(project['project']['project']['name'], 'trackersync')
            self.assertEqual(project['stats']['totals']['total_events'], 12)
            self.assertEqual(project['stats']['events'][0]['event'], 'page_view')
            self.assertIsNone(project['pages'])
            self.assertIsNone(project['events'])
            self.assertIsNone(project['insights'])
            self.assertEqual(project['unavailableSections']['pages'], {'status': 403, 'code': 'PRO_REQUIRED'})
            self.assertEqual(project['unavailableSections']['insights'], {'status': 403, 'code': 'PRO_REQUIRED'})
            self.assertEqual(project['unavailableSections']['events'], {'status': 403, 'code': 'PRO_REQUIRED'})

    def test_non_plan_errors_propagate(self):
        import tempfile
        for status_code, error_code in ((401, 'AUTH_REQUIRED'), (403, 'FORBIDDEN'), (500, 'INTERNAL_ERROR')):
            with self.subTest(status_code=status_code), tempfile.TemporaryDirectory() as tmp:
                state_path = pathlib.Path(tmp) / 'state.json'
                state_path.write_text(json.dumps(_connected_state()))
                fake = FakeAgentAnalytics()
                fake.enqueue('list_projects', {'projects': [{'id': 'proj_1', 'name': 'docs'}]})
                fake.enqueue('get_agent_analytics_usage_limits', {'tier': 'pro', 'usage': {}, 'limits': {}})
                fake.enqueue('analytics_overview', {'totals': {'unique_users': 1, 'total_events': 1}, 'events': [], 'sessions': {}, 'timeSeries': []})

                def opener(method, url, headers, body, timeout, status_code=status_code, error_code=error_code, fake=fake):
                    if method == 'POST' and urlparse(url).path == '/mcp':
                        payload = json.loads(body.decode('utf-8'))
                        if payload.get('method') == 'tools/call' and payload['params']['name'] == 'analytics_pages':
                            return status_code, {'Content-Type': 'application/json'}, json.dumps({'error': error_code, 'message': 'Upstream request failed'}).encode()
                    return fake(method, url, headers, body, timeout)

                backend = _backend(state_path, opener)
                with self.assertRaises(plugin_api.AgentAnalyticsAPIError) as raised:
                    backend.get_summary(days=7)
                self.assertEqual(raised.exception.status_code, status_code)
                self.assertEqual(raised.exception.error_code, error_code)

    def test_summary_route_preserves_upstream_status(self):
        class StubBackend:
            def get_summary(self, days):
                raise plugin_api.AgentAnalyticsAPIError(401, 'AUTH_REQUIRED', 'Authentication required')

        original = plugin_api.backend
        plugin_api.backend = StubBackend()
        try:
            with self.assertRaises(plugin_api.HTTPException) as raised:
                asyncio.run(plugin_api.summary(days=7))
        finally:
            plugin_api.backend = original
        self.assertEqual(raised.exception.status_code, 401)
        self.assertEqual(raised.exception.detail, {'error': 'AUTH_REQUIRED', 'message': 'Authentication required'})

    def test_callback_route_renders_html_and_rejects_legacy_query(self):
        class StubBackend:
            def __init__(self):
                self.calls = []

            def complete_oauth_code(self, code, state):
                self.calls.append((code, state))
                return {'status': 'connected'}

            def _stop_callback_server(self):
                return None

        original = plugin_api.backend
        stub = StubBackend()
        plugin_api.backend = stub
        try:
            response = asyncio.run(plugin_api.auth_callback(code='authcode', state='state_1'))
            legacy = asyncio.run(plugin_api.auth_callback(request_id='req_old', exchange_code='aae_old'))
        finally:
            plugin_api.backend = original
        self.assertEqual(stub.calls, [('authcode', 'state_1')])
        body = response.body.decode('utf-8')
        self.assertIn('<!doctype html>', body)
        self.assertIn('window.close();', body)
        self.assertEqual(legacy.status_code, 400)
        legacy_body = legacy.body.decode('utf-8')
        self.assertIn('retired agent-session login', legacy_body)

    def test_callback_route_runtime_errors_render_html(self):
        class StubBackend:
            def complete_oauth_code(self, code, state):
                raise RuntimeError('Unknown auth request')

            def _stop_callback_server(self):
                return None

        original = plugin_api.backend
        plugin_api.backend = StubBackend()
        try:
            response = asyncio.run(plugin_api.auth_callback(code='bad', state='bad'))
        finally:
            plugin_api.backend = original
        self.assertEqual(response.status_code, 400)
        body = response.body.decode('utf-8')
        self.assertIn('Login could not be completed', body)
        self.assertNotIn('{"detail"', body)

    def test_reuses_registered_client_for_the_same_redirect(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            state_path = pathlib.Path(tmp) / 'state.json'
            state_path.write_text(json.dumps({
                'auth': {
                    'status': 'signed_out',
                    'oauth': {
                        'clientId': 'client_existing',
                        'tokenEndpoint': 'https://mcp.agentanalytics.sh/token',
                        'redirectUris': [REDIRECT],
                        'resource': 'https://mcp.agentanalytics.sh/mcp',
                    },
                },
            }))
            fake = FakeAgentAnalytics()
            backend = _backend(state_path, fake)
            status = backend.start_auth()
            self.assertNotIn('/register', fake.paths())
            query = parse_qs(urlparse(status['auth']['pendingAuthRequest']['authorizeUrl']).query)
            self.assertEqual(query['client_id'], ['client_existing'])

    def test_disconnect_clears_tokens_and_keeps_the_client_registration(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            state_path = pathlib.Path(tmp) / 'state.json'
            state_path.write_text(json.dumps(_connected_state()))
            backend = _backend(state_path, FakeAgentAnalytics())
            status = backend.disconnect()
            self.assertFalse(status['auth']['connected'])
            saved = json.loads(state_path.read_text())
            self.assertIsNone(saved['auth']['accessToken'])
            self.assertEqual(saved['auth']['oauth']['clientId'], 'client_hermes')

    def test_select_project_uses_list_projects(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            state_path = pathlib.Path(tmp) / 'state.json'
            state_path.write_text(json.dumps(_connected_state()))
            fake = FakeAgentAnalytics()
            fake.enqueue('list_projects', {'projects': [
                {'id': 'proj_1', 'name': 'docs', 'allowed_origins': ['https://docs.agentanalytics.sh']},
            ]})
            backend = _backend(state_path, fake)
            status = backend.select_project('proj_1')
            self.assertEqual(status['selectedProject']['name'], 'docs')
            self.assertEqual(fake.tool_calls[0]['name'], 'list_projects')

    def test_expired_pending_login_is_cleared_on_poll(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            state_path = pathlib.Path(tmp) / 'state.json'
            state_path.write_text(json.dumps({
                'auth': {
                    'status': 'pending',
                    'authScheme': None,
                    'pendingAuthRequest': {
                        'authRequestId': 'state_old',
                        'authorizeUrl': 'https://mcp.agentanalytics.sh/authorize?state=state_old',
                        'expiresAt': FIXED_NOW - 1,
                        'completionMode': 'callback',
                        'codeVerifier': 'verifier',
                    },
                },
            }))
            backend = _backend(state_path, FakeAgentAnalytics())
            status = backend.poll_auth()
            self.assertEqual(status['auth']['status'], 'signed_out')
            self.assertIsNone(status['auth']['pendingAuthRequest'])
            self.assertIn('expired', status['auth']['lastError'])

    def test_session_expiry_reinitializes_and_retries_the_tool(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            state_path = pathlib.Path(tmp) / 'state.json'
            state_path.write_text(json.dumps(_connected_state()))
            fake = FakeAgentAnalytics()
            fake.expire_session_once = True
            fake.enqueue('list_projects', {'projects': [{'id': 'proj_1', 'name': 'docs'}]})
            backend = _backend(state_path, fake)
            status = backend.get_status()
            self.assertEqual(status['projects'][0]['name'], 'docs')
            methods = []
            for call in fake.calls:
                if urlparse(call['url']).path == '/mcp' and call['method'] == 'POST' and call['body']:
                    methods.append(json.loads(call['body'].decode('utf-8'))['method'])
            self.assertEqual(methods.count('initialize'), 2)
            self.assertEqual(methods.count('tools/call'), 2)

    def _queue_summary(self, fake, *, pages_error, second_project=False):
        projects = [{'id': 'proj_1', 'name': 'docs', 'allowed_origins': 'https://docs.agentanalytics.sh'}]
        if second_project:
            projects.append({'id': 'proj_2', 'name': 'site', 'allowed_origins': 'https://agentanalytics.sh'})
        fake.enqueue('list_projects', {'projects': projects, 'tier': 'pro'})
        fake.enqueue('get_agent_analytics_usage_limits', {
            'tier': 'pro',
            'usage': {'total_reads_this_month': 4},
            'limits': {'retention_days': 365},
        })
        for name in [project['name'] for project in projects]:
            fake.enqueue('analytics_overview', {
                'totals': {'unique_users': 4, 'total_events': 12},
                'events': [{'event': 'page_view', 'count': 12}],
                'sessions': {'total_sessions': 9, 'bounce_rate': 0.2, 'avg_duration': 12},
                'timeSeries': [{'bucket': _today(), 'total_events': 3, 'unique_users': 2}],
            })
            if pages_error:
                fake.enqueue('analytics_pages', {'error': 'PRO_REQUIRED', 'message': 'pages'}, error=True)
            else:
                fake.enqueue('analytics_pages', {'entry_pages': [{'page': '/docs' if name == 'docs' else '/', 'sessions': 4}]})
            fake.enqueue('properties', {'events': [{'event': 'page_view', 'count': 12}]})
            fake.enqueue('analytics_insights', {
                'metrics': {'total_events': {'current': 12, 'previous': 10, 'change': 2, 'change_pct': 20}},
                'trend': 'growing',
            })


class LoopbackCallbackTests(unittest.TestCase):
    def test_loopback_callback_completes_and_escapes_error_text(self):
        from oauth_callback import LoopbackOAuthServer

        class FakeBackend:
            def __init__(self):
                self.done = None
                self.failed = None

            def complete_oauth_code(self, code, state):
                self.done = (code, state)

            def fail_oauth(self, state, error, description=''):
                self.failed = (state, error, description)

        backend = FakeBackend()
        server = LoopbackOAuthServer(backend, port=0)
        server.start()
        try:
            with urlopen(server.redirect_uri + '?code=abc&state=xyz', timeout=5) as response:
                body = response.read().decode('utf-8')
                self.assertEqual(response.status, 200)
            self.assertEqual(backend.done, ('abc', 'xyz'))
            self.assertIn('Login complete', body)
            self.assertIn('window.close();', body)
        finally:
            server.stop()
            if server.thread:
                server.thread.join(timeout=2)

        error_server = LoopbackOAuthServer(backend, port=0)
        error_server.start()
        try:
            with self.assertRaises(HTTPError) as raised:
                urlopen(error_server.redirect_uri + '?error=access_denied&error_description=%3Cscript%3Ealert(1)%3C%2Fscript%3E', timeout=5)
            body = raised.exception.read().decode('utf-8')
            self.assertEqual(raised.exception.code, 400)
            self.assertIn('&lt;script&gt;', body)
            self.assertNotIn('<script>', body)
            self.assertEqual(backend.failed[0], '')
            self.assertEqual(backend.failed[1], 'access_denied')
        finally:
            error_server.stop()
            if error_server.thread:
                error_server.thread.join(timeout=2)

    def test_loopback_callback_rejects_missing_and_empty_state(self):
        import tempfile
        from oauth_callback import LoopbackOAuthServer

        with tempfile.TemporaryDirectory() as tmp:
            state_path = pathlib.Path(tmp) / 'state.json'
            fake = FakeAgentAnalytics()
            backend = _backend(state_path, fake)
            backend.start_auth()
            for query in ('?code=nope', '?code=nope&state=', '?code=nope&state=%20'):
                server = LoopbackOAuthServer(backend, port=0)
                server.start()
                try:
                    with self.assertRaises(HTTPError) as raised:
                        urlopen(server.redirect_uri + query, timeout=5)
                    body = raised.exception.read().decode('utf-8')
                    self.assertEqual(raised.exception.code, 400)
                    self.assertIn(plugin_api.MISSING_OAUTH_STATE_MESSAGE, body)
                finally:
                    server.stop()
                    if server.thread:
                        server.thread.join(timeout=2)
            self.assertNotIn('/token', ''.join(fake.paths()))
            saved = json.loads(state_path.read_text())
            self.assertIsNotNone(saved['auth']['pendingAuthRequest'])


if __name__ == '__main__':
    unittest.main()
