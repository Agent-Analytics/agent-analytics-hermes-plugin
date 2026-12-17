"""OAuth 2.1 + PKCE client for the Agent Analytics hosted MCP server.

Discovery follows the MCP authorization profile: the resource metadata URL from
WWW-Authenticate, then RFC 9728 protected-resource metadata, then RFC 8414
authorization-server metadata. Public clients register dynamically and prove
possession of the authorization code with an S256 PKCE verifier.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
from typing import Any, Dict, Optional
from urllib.parse import urlencode, urlparse

from api_errors import AgentAnalyticsAPIError
from net import HttpOpener, http_request

MCP_URL = 'https://mcp.agentanalytics.sh/mcp'
DEFAULT_SCOPES = ('account:read', 'projects:read', 'analytics:read')
CLIENT_NAME = 'Agent Analytics Hermes Plugin'

_RESOURCE_METADATA = re.compile(r'resource_metadata\s*=\s*(?:"([^"]+)"|([^\s,]+))', re.IGNORECASE)


def make_pkce() -> tuple[str, str]:
    """Return a (verifier, S256 challenge) pair. Both are 43 unpadded base64url characters."""
    verifier = _b64url(os.urandom(32))
    challenge = _b64url(hashlib.sha256(verifier.encode('ascii')).digest())
    return verifier, challenge


def discover(mcp_url: str = MCP_URL, opener: Optional[HttpOpener] = None) -> Dict[str, Any]:
    protected = _protected_resource(mcp_url, opener)
    issuers = protected.get('authorization_servers') or []
    if not issuers or not isinstance(issuers[0], str):
        raise AgentAnalyticsAPIError(502, 'OAUTH_DISCOVERY', 'Protected resource metadata did not name an authorization server.', protected)
    metadata = _authorization_server_metadata(issuers[0], opener)
    for field in ('authorization_endpoint', 'token_endpoint'):
        if not metadata.get(field):
            raise AgentAnalyticsAPIError(502, 'OAUTH_DISCOVERY', f'Authorization server metadata is missing {field}.', metadata)
    return {
        'resource': protected.get('resource') or mcp_url,
        'issuer': metadata.get('issuer') or issuers[0],
        'authorization_endpoint': metadata['authorization_endpoint'],
        'token_endpoint': metadata['token_endpoint'],
        'registration_endpoint': metadata.get('registration_endpoint'),
        'scopes_supported': metadata.get('scopes_supported') or protected.get('scopes_supported') or [],
        'code_challenge_methods_supported': metadata.get('code_challenge_methods_supported') or [],
        'grant_types_supported': metadata.get('grant_types_supported') or [],
    }


def register_client(
    registration_endpoint: str,
    *,
    redirect_uri: str,
    scopes: tuple[str, ...] = DEFAULT_SCOPES,
    opener: Optional[HttpOpener] = None,
    client_name: str = CLIENT_NAME,
) -> Dict[str, Any]:
    payload = {
        'client_name': client_name,
        'redirect_uris': [redirect_uri],
        'grant_types': ['authorization_code', 'refresh_token'],
        'response_types': ['code'],
        'token_endpoint_auth_method': 'none',
        'application_type': 'native',
        'scope': ' '.join(scopes),
    }
    result = http_request(
        'POST',
        registration_endpoint,
        headers={'Content-Type': 'application/json', 'Accept': 'application/json'},
        body=json.dumps(payload).encode('utf-8'),
        opener=opener,
    )
    data = _json_object(result)
    if result.status not in (200, 201) or not data.get('client_id'):
        raise _oauth_error(result.status or 502, data, 'Client registration failed.', 'REGISTRATION_FAILED')
    return data


def build_authorize_url(
    *,
    authorization_endpoint: str,
    client_id: str,
    redirect_uri: str,
    state: str,
    code_challenge: str,
    resource: str,
    scopes: tuple[str, ...] = DEFAULT_SCOPES,
) -> str:
    query = urlencode({
        'response_type': 'code',
        'client_id': client_id,
        'redirect_uri': redirect_uri,
        'scope': ' '.join(scopes),
        'state': state,
        'code_challenge': code_challenge,
        'code_challenge_method': 'S256',
        'resource': resource,
    })
    separator = '&' if '?' in authorization_endpoint else '?'
    return f'{authorization_endpoint}{separator}{query}'


def exchange_authorization_code(
    *,
    token_endpoint: str,
    client_id: str,
    code: str,
    code_verifier: str,
    redirect_uri: str,
    resource: str,
    client_secret: Optional[str] = None,
    opener: Optional[HttpOpener] = None,
) -> Dict[str, Any]:
    form = {
        'grant_type': 'authorization_code',
        'code': code,
        'client_id': client_id,
        'code_verifier': code_verifier,
        'redirect_uri': redirect_uri,
        'resource': resource,
    }
    if client_secret:
        form['client_secret'] = client_secret
    return _token_request(token_endpoint, form, opener)


def refresh_access_token(
    *,
    token_endpoint: str,
    client_id: str,
    refresh_token: str,
    resource: str,
    client_secret: Optional[str] = None,
    opener: Optional[HttpOpener] = None,
) -> Dict[str, Any]:
    form = {
        'grant_type': 'refresh_token',
        'refresh_token': refresh_token,
        'client_id': client_id,
        'resource': resource,
    }
    if client_secret:
        form['client_secret'] = client_secret
    return _token_request(token_endpoint, form, opener)


def parse_authorization_input(value: str, explicit_state: str = '') -> tuple[str, str]:
    """Accept a bare code, a query string, or the full callback URL."""
    text = (value or '').strip()
    state = explicit_state or ''
    if not text:
        return '', state
    if '://' in text or text.startswith('?'):
        parsed = urlparse(text if '://' in text else f'http://localhost/{text}')
        query = _query(parsed.query)
        return query.get('code', ''), query.get('state', state) or state
    if 'code=' in text or 'state=' in text:
        query = _query(text[1:] if text.startswith('?') else text)
        return query.get('code', ''), query.get('state', state) or state
    return text, state


def _token_request(token_endpoint: str, form: Dict[str, str], opener: Optional[HttpOpener]) -> Dict[str, Any]:
    result = http_request(
        'POST',
        token_endpoint,
        headers={'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json'},
        body=urlencode(form).encode('utf-8'),
        opener=opener,
    )
    data = _json_object(result)
    if result.status != 200 or not data.get('access_token'):
        raise _oauth_error(result.status or 502, data, 'Token request failed.', 'TOKEN_ERROR')
    return data


def _protected_resource(mcp_url: str, opener: Optional[HttpOpener]) -> Dict[str, Any]:
    probe = http_request(
        'GET',
        mcp_url,
        headers={'Accept': 'application/json, text/event-stream'},
        opener=opener,
    )
    metadata_url = _resource_metadata_url(probe.header('www-authenticate') or '')
    origin = _origin(mcp_url)
    candidates = []
    if metadata_url:
        candidates.append(metadata_url)
    candidates.extend([
        f'{origin}/.well-known/oauth-protected-resource/mcp',
        f'{origin}/.well-known/oauth-protected-resource',
    ])
    seen = set()
    last_status = probe.status
    last_payload: Dict[str, Any] = {}
    for url in candidates:
        if not url or url in seen:
            continue
        seen.add(url)
        fetched = http_request('GET', url, headers={'Accept': 'application/json'}, opener=opener)
        last_status = fetched.status
        payload = _json_object(fetched)
        last_payload = payload
        if fetched.status == 200 and isinstance(payload.get('authorization_servers'), list):
            return payload
    raise AgentAnalyticsAPIError(
        last_status or 502,
        'OAUTH_DISCOVERY',
        'Could not load OAuth protected resource metadata.',
        last_payload,
    )


def _authorization_server_metadata(issuer: str, opener: Optional[HttpOpener]) -> Dict[str, Any]:
    issuer = issuer.rstrip('/')
    parsed = urlparse(issuer)
    candidates = []
    if parsed.path and parsed.path != '/':
        candidates.append(f'{parsed.scheme}://{parsed.netloc}/.well-known/oauth-authorization-server{parsed.path}')
    candidates.append(f'{issuer}/.well-known/oauth-authorization-server')
    last_status = 502
    last_payload: Dict[str, Any] = {}
    for url in candidates:
        fetched = http_request('GET', url, headers={'Accept': 'application/json'}, opener=opener)
        last_status = fetched.status
        payload = _json_object(fetched)
        last_payload = payload
        if fetched.status == 200 and payload.get('authorization_endpoint') and payload.get('token_endpoint'):
            return payload
    raise AgentAnalyticsAPIError(
        last_status or 502,
        'OAUTH_DISCOVERY',
        'Could not load OAuth authorization server metadata.',
        last_payload,
    )


def _resource_metadata_url(header: str) -> str:
    match = _RESOURCE_METADATA.search(header or '')
    if not match:
        return ''
    return match.group(1) or match.group(2) or ''


def _origin(url: str) -> str:
    parsed = urlparse(url)
    return f'{parsed.scheme}://{parsed.netloc}'


def _query(text: str) -> Dict[str, str]:
    from urllib.parse import parse_qs

    parsed = parse_qs(text, keep_blank_values=False)
    return {key: values[0] for key, values in parsed.items() if values}


def _json_object(result: Any) -> Dict[str, Any]:
    try:
        payload = result.json()
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def _oauth_error(status: int, payload: Dict[str, Any], fallback: str, fallback_code: str) -> AgentAnalyticsAPIError:
    code = payload.get('error') or fallback_code
    message = payload.get('error_description') or payload.get('message') or fallback
    return AgentAnalyticsAPIError(status, str(code), str(message), payload)


def _b64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode('ascii').rstrip('=')
