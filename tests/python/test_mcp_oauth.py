import base64
import hashlib
import json
import pathlib
import sys
import unittest
from urllib.parse import parse_qs, urlparse

DASHBOARD = pathlib.Path(__file__).resolve().parents[2] / 'dashboard'
sys.path.insert(0, str(DASHBOARD))

from fakes import AUTHORIZATION_METADATA, RESOURCE_METADATA, FakeAgentAnalytics, json_response
from mcp_oauth import (
    build_authorize_url,
    discover,
    exchange_authorization_code,
    make_pkce,
    parse_authorization_input,
    refresh_access_token,
    register_client,
)
from net import USER_AGENT


class PkceTests(unittest.TestCase):
    def test_s256_challenge_is_unpadded_base64url_sha256(self):
        verifier, challenge = make_pkce()
        digest = hashlib.sha256(verifier.encode('ascii')).digest()
        expected = base64.urlsafe_b64encode(digest).decode('ascii').rstrip('=')
        self.assertEqual(challenge, expected)
        self.assertEqual(len(challenge), 43)
        self.assertRegex(challenge, r'^[A-Za-z0-9_-]{43}$')
        self.assertRegex(verifier, r'^[A-Za-z0-9_-]{43,128}$')


class DiscoveryTests(unittest.TestCase):
    def test_discovery_follows_www_authenticate_resource_metadata(self):
        fake = FakeAgentAnalytics()
        discovered = discover('https://mcp.agentanalytics.sh/mcp', opener=fake)
        self.assertEqual(discovered['resource'], 'https://mcp.agentanalytics.sh/mcp')
        self.assertEqual(discovered['authorization_endpoint'], 'https://mcp.agentanalytics.sh/authorize')
        self.assertEqual(discovered['token_endpoint'], 'https://mcp.agentanalytics.sh/token')
        self.assertEqual(discovered['registration_endpoint'], 'https://mcp.agentanalytics.sh/register')
        self.assertIn('S256', discovered['code_challenge_methods_supported'])
        self.assertEqual(fake.calls[0]['headers']['User-Agent'], USER_AGENT)
        self.assertEqual(urlparse(fake.calls[1]['url']).path, '/.well-known/oauth-protected-resource/mcp')
        self.assertEqual(urlparse(fake.calls[2]['url']).path, '/.well-known/oauth-authorization-server')

    def test_discovery_falls_back_to_well_known_urls_without_www_authenticate(self):
        seen = []

        def opener(method, url, headers, body, timeout):
            seen.append(url)
            if url.endswith('/mcp') and method == 'GET':
                return json_response(b'', 401)
            if url.endswith('/.well-known/oauth-protected-resource/mcp'):
                return json_response(b'', 404)
            if url.endswith('/.well-known/oauth-protected-resource'):
                return json_response(RESOURCE_METADATA)
            if url.endswith('/.well-known/oauth-authorization-server'):
                return json_response(AUTHORIZATION_METADATA)
            raise AssertionError(url)

        discovered = discover('https://mcp.agentanalytics.sh/mcp', opener=opener)
        self.assertEqual(discovered['issuer'], 'https://mcp.agentanalytics.sh')
        self.assertTrue(any(url.endswith('/.well-known/oauth-protected-resource') for url in seen))


class RegistrationAndTokenTests(unittest.TestCase):
    def test_register_exchange_and_refresh_rotation(self):
        fake = FakeAgentAnalytics()
        fake.refresh_tokens = {
            'access_token': 'access_2',
            'refresh_token': 'refresh_2',
            'expires_in': 1800,
            'token_type': 'Bearer',
        }
        registered = register_client(
            'https://mcp.agentanalytics.sh/register',
            redirect_uri='http://127.0.0.1:8734/callback',
            opener=fake,
        )
        registration = json.loads(fake.calls[-1]['body'].decode('utf-8'))
        self.assertEqual(registered['client_id'], 'client_hermes')
        self.assertEqual(registration['token_endpoint_auth_method'], 'none')
        self.assertEqual(registration['redirect_uris'], ['http://127.0.0.1:8734/callback'])
        self.assertEqual(registration['grant_types'], ['authorization_code', 'refresh_token'])
        self.assertNotIn('client_secret', registration)

        verifier, challenge = make_pkce()
        url = build_authorize_url(
            authorization_endpoint='https://mcp.agentanalytics.sh/authorize',
            client_id=registered['client_id'],
            redirect_uri='http://127.0.0.1:8734/callback',
            state='state_1',
            code_challenge=challenge,
            resource='https://mcp.agentanalytics.sh/mcp',
        )
        query = parse_qs(urlparse(url).query)
        self.assertEqual(query['code_challenge_method'], ['S256'])
        self.assertEqual(query['code_challenge'], [challenge])
        self.assertEqual(query['resource'], ['https://mcp.agentanalytics.sh/mcp'])
        self.assertEqual(query['response_type'], ['code'])

        exchanged = exchange_authorization_code(
            token_endpoint='https://mcp.agentanalytics.sh/token',
            client_id='client_hermes',
            code='authcode',
            code_verifier=verifier,
            redirect_uri='http://127.0.0.1:8734/callback',
            resource='https://mcp.agentanalytics.sh/mcp',
            opener=fake,
        )
        form = parse_qs(fake.calls[-1]['body'].decode('utf-8'))
        self.assertEqual(form['grant_type'], ['authorization_code'])
        self.assertEqual(form['code_verifier'], [verifier])
        self.assertEqual(form['resource'], ['https://mcp.agentanalytics.sh/mcp'])
        self.assertEqual(exchanged['refresh_token'], 'refresh_1')

        refreshed = refresh_access_token(
            token_endpoint='https://mcp.agentanalytics.sh/token',
            client_id='client_hermes',
            refresh_token='refresh_1',
            resource='https://mcp.agentanalytics.sh/mcp',
            opener=fake,
        )
        refresh_form = parse_qs(fake.calls[-1]['body'].decode('utf-8'))
        self.assertEqual(refresh_form['grant_type'], ['refresh_token'])
        self.assertEqual(refresh_form['refresh_token'], ['refresh_1'])
        self.assertEqual(refresh_form['resource'], ['https://mcp.agentanalytics.sh/mcp'])
        self.assertEqual(refreshed['access_token'], 'access_2')
        self.assertEqual(refreshed['refresh_token'], 'refresh_2')

    def test_refresh_invalid_grant_raises_machine_readable_error(self):
        fake = FakeAgentAnalytics()
        fake.token_error = {'error': 'invalid_grant', 'error_description': 'refresh token expired'}
        from api_errors import AgentAnalyticsAPIError

        with self.assertRaises(AgentAnalyticsAPIError) as raised:
            refresh_access_token(
                token_endpoint='https://mcp.agentanalytics.sh/token',
                client_id='client_hermes',
                refresh_token='refresh_old',
                resource='https://mcp.agentanalytics.sh/mcp',
                opener=fake,
            )
        self.assertEqual(raised.exception.status_code, 400)
        self.assertEqual(raised.exception.error_code, 'invalid_grant')
        self.assertIn('expired', str(raised.exception))


class PasteParserTests(unittest.TestCase):
    def test_parse_authorization_input_accepts_url_query_and_bare_code(self):
        self.assertEqual(
            parse_authorization_input('http://127.0.0.1:8734/callback?code=abc&state=xyz'),
            ('abc', 'xyz'),
        )
        self.assertEqual(parse_authorization_input('code=only-code&state=s2'), ('only-code', 's2'))
        self.assertEqual(parse_authorization_input('bare', 'explicit'), ('bare', 'explicit'))


if __name__ == '__main__':
    unittest.main()
