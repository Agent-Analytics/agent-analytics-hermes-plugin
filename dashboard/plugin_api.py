from __future__ import annotations

import json
import os
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Optional
from urllib.parse import urlparse

_DASHBOARD_DIR = Path(__file__).resolve().parent
if str(_DASHBOARD_DIR) not in sys.path:
    sys.path.insert(0, str(_DASHBOARD_DIR))

from api_errors import AgentAnalyticsAPIError
from mcp_client import McpClient, McpSessionExpired, McpUnauthorized
from mcp_oauth import (
    CLIENT_NAME,
    DEFAULT_SCOPES,
    MCP_URL,
    build_authorize_url,
    discover,
    exchange_authorization_code,
    make_pkce,
    parse_authorization_input,
    refresh_access_token,
    register_client,
)
from oauth_callback import LoopbackOAuthServer, callback_page
from summary_map import (
    events_payload,
    insight_period,
    insights_payload,
    overview_to_stats,
    pages_payload,
    project_shell,
    today_event_count,
    usage_payload,
)

try:
    from fastapi import APIRouter, HTTPException
    from fastapi.responses import HTMLResponse
except ModuleNotFoundError:  # pragma: no cover - test fallback when FastAPI is unavailable
    class HTTPException(Exception):
        def __init__(self, status_code: int, detail: Any):
            super().__init__(detail)
            self.status_code = status_code
            self.detail = detail

    class APIRouter:  # minimal decorator-compatible fallback for unit tests
        def get(self, _path: str):
            def decorator(fn):
                return fn
            return decorator

        def post(self, _path: str):
            def decorator(fn):
                return fn
            return decorator

    class HTMLResponse:
        media_type = 'text/html'

        def __init__(self, content: str, status_code: int = 200):
            self.content = content
            self.status_code = status_code
            self.body = content.encode('utf-8')

PLUGIN_ID = 'agent-analytics'
PLUGIN_STATE_FILE = 'agent-analytics-hermes-plugin.json'
PLUGIN_VERSION = '0.2.0'
PREFERRED_CALLBACK_PORT = 8734
AUTH_TTL_SECONDS = 10 * 60
REFRESH_SKEW_SECONDS = 60
MISSING_OAUTH_STATE_MESSAGE = 'Missing OAuth state. Start sign-in again.'
PENDING_EXPIRED_MESSAGE = 'The login request expired. Start sign-in again.'
LEGACY_REAUTH_MESSAGE = (
    'Agent Analytics retired the previous agent-session login. '
    'Sign in again to connect Hermes through MCP. '
    'Approve access in the browser, and this Signals tab will keep updating on its own.'
)
CALLBACK_INSTRUCTIONS = (
    'Approve access in the browser. This tab updates on its own when approval finishes. '
    'If the browser cannot reach this computer, copy the full callback URL from the address bar and paste it below.'
)
CODE_INSTRUCTIONS = (
    'This computer could not open a local login callback. Approve access in the browser, '
    'then copy the full callback URL from the address bar (it contains code=) and paste it below.'
)
REAUTH_MESSAGE = 'Your Agent Analytics session expired. Sign in again to reconnect.'

router = APIRouter()
CallbackOpener = Callable[[], tuple]


def default_state_path() -> Path:
    hermes_home = Path(os.environ.get('HERMES_HOME') or (Path.home() / '.hermes'))
    return hermes_home / 'state' / PLUGIN_STATE_FILE


def _empty_state() -> Dict[str, Any]:
    return {
        'auth': {
            'status': 'signed_out',
            'connected': False,
            'accountSummary': None,
            'tier': None,
            'accessToken': None,
            'refreshToken': None,
            'accessExpiresAt': None,
            'refreshExpiresAt': None,
            'tokenType': None,
            'scope': None,
            'authScheme': None,
            'oauth': None,
            'pendingAuthRequest': None,
            'lastError': None,
            'migrationRequired': False,
        },
        'selectedProject': None,
    }


class AgentAnalyticsBackend:
    def __init__(
        self,
        *,
        state_path: Optional[Path] = None,
        mcp_url: str = MCP_URL,
        opener: Optional[Callable] = None,
        callback_opener: Optional[CallbackOpener] = None,
        now: Optional[Callable[[], float]] = None,
    ):
        self.state_path = state_path or default_state_path()
        self.mcp_url = mcp_url
        self.opener = opener
        self.callback_opener = callback_opener
        self.now = now or _unix_now
        self._lock = threading.Lock()
        self._mcp: Optional[McpClient] = None
        self._callback_server: Optional[LoopbackOAuthServer] = None

    def load_state(self) -> Dict[str, Any]:
        if not self.state_path.exists():
            return _empty_state()
        data = json.loads(self.state_path.read_text())
        state = _empty_state()
        state.update({key: value for key, value in data.items() if key != 'auth'})
        state['auth'].update(data.get('auth') or {})
        return state

    def save_state(self, state: Dict[str, Any]) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(state, indent=2, sort_keys=True))
        try:
            os.chmod(self.state_path, 0o600)
        except OSError:
            pass

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            state = self._prepare_state()
            projects: list = []
            if _session_is_connected(state['auth']):
                try:
                    projects = self._list_projects(state)
                    self.save_state(state)
                except AgentAnalyticsAPIError as exc:
                    if not state['auth'].get('accessToken'):
                        self.save_state(state)
                    elif exc.status_code == 401:
                        self._clear_session(state, REAUTH_MESSAGE)
                        self.save_state(state)
                    else:
                        state['auth']['lastError'] = str(exc)
                        self.save_state(state)
            return self._normalize_status(state, projects)

    def start_auth(self) -> Dict[str, Any]:
        with self._lock:
            state = self._prepare_state()
            discovery = discover(self.mcp_url, opener=self.opener)
            challenge_methods = discovery.get('code_challenge_methods_supported') or []
            if challenge_methods and 'S256' not in challenge_methods:
                raise AgentAnalyticsAPIError(400, 'OAUTH_DISCOVERY', 'Authorization server does not support PKCE S256.')
            grant_types = discovery.get('grant_types_supported') or []
            if grant_types and 'refresh_token' not in grant_types:
                raise AgentAnalyticsAPIError(400, 'OAUTH_DISCOVERY', 'Authorization server does not support refresh tokens.')
            redirect_uri, completion_mode = self._open_callback(state)
            oauth = self._ensure_client(state, discovery, redirect_uri)
            verifier, challenge = make_pkce()
            oauth_state = os.urandom(24).hex()
            authorize_url = build_authorize_url(
                authorization_endpoint=discovery['authorization_endpoint'],
                client_id=oauth['clientId'],
                redirect_uri=redirect_uri,
                state=oauth_state,
                code_challenge=challenge,
                resource=discovery['resource'],
                scopes=DEFAULT_SCOPES,
            )
            state['auth'].update({
                'status': 'pending',
                'connected': False,
                'accessToken': None,
                'refreshToken': None,
                'accessExpiresAt': None,
                'refreshExpiresAt': None,
                'tokenType': None,
                'scope': None,
                'authScheme': None,
                'accountSummary': None,
                'tier': None,
                'lastError': None,
                'migrationRequired': False,
                'pendingAuthRequest': {
                    'authRequestId': oauth_state,
                    'authorizeUrl': authorize_url,
                    'expiresAt': int(self._now() + AUTH_TTL_SECONDS),
                    'completionMode': completion_mode,
                    'codeVerifier': verifier,
                    'redirectUri': redirect_uri,
                    'clientId': oauth['clientId'],
                    'clientSecret': oauth.get('clientSecret'),
                    'tokenEndpoint': discovery['token_endpoint'],
                    'resource': discovery['resource'],
                    'instructions': CODE_INSTRUCTIONS if completion_mode == 'code' else CALLBACK_INSTRUCTIONS,
                },
            })
            self.save_state(state)
            return self._normalize_status(state)

    def poll_auth(self) -> Dict[str, Any]:
        with self._lock:
            state = self._prepare_state()
            pending = state['auth'].get('pendingAuthRequest')
            if not pending:
                if _session_is_connected(state['auth']):
                    projects = self._list_projects(state)
                    self.save_state(state)
                    return self._normalize_status(state, projects)
                raise RuntimeError('No pending auth request')
            if self._expire_pending(state):
                return self._normalize_status(state)
            return self._normalize_status(state)

    def complete_oauth_code(self, code: str, oauth_state: str = '') -> Dict[str, Any]:
        with self._lock:
            return self._complete_oauth_code_locked(code, oauth_state)

    def submit_authorization_code(self, raw: str, explicit_state: str = '') -> Dict[str, Any]:
        code, parsed_state = parse_authorization_input(raw, explicit_state)
        result = self.complete_oauth_code(code, parsed_state)
        self._stop_callback_server()
        return result

    def fail_oauth(self, oauth_state: str, error: str, description: str = '') -> None:
        with self._lock:
            state = self._prepare_state()
            pending = state['auth'].get('pendingAuthRequest') or {}
            if oauth_state and pending.get('authRequestId') not in {None, '', oauth_state}:
                raise RuntimeError('Unknown auth request')
            state['auth']['pendingAuthRequest'] = None
            state['auth']['status'] = 'signed_out'
            state['auth']['connected'] = False
            state['auth']['lastError'] = description or error or 'Login was not completed.'
            self.save_state(state)

    def disconnect(self) -> Dict[str, Any]:
        with self._lock:
            state = self._prepare_state()
            oauth = state['auth'].get('oauth')
            state['auth'] = _empty_state()['auth']
            state['auth']['oauth'] = oauth
            self._mcp = None
            self._stop_callback_server()
            self.save_state(state)
            return self._normalize_status(state)

    def select_project(self, project_id: str) -> Dict[str, Any]:
        with self._lock:
            state = self._prepare_state()
            projects = self._list_projects(state)
            project = next((item for item in projects if str(item.get('id')) == str(project_id)), None)
            if not project:
                raise RuntimeError('Project not found')
            state['selectedProject'] = {
                'id': project.get('id'),
                'name': project.get('name'),
                'allowedOrigins': project.get('allowed_origins'),
            }
            self.save_state(state)
            return self._normalize_status(state, projects)

    def get_summary(self, days: int = 7) -> Dict[str, Any]:
        with self._lock:
            state = self._prepare_state()
            if not _session_is_connected(state['auth']):
                raise RuntimeError('Not connected')
            days = _bounded_days(days)
            projects = self._list_projects(state)
            account_usage, usage_failure = self._optional_section(
                state,
                'get_agent_analytics_usage_limits',
                {},
            )
            if isinstance(account_usage, dict) and account_usage.get('tier') and not state['auth'].get('tier'):
                state['auth']['tier'] = account_usage.get('tier')
            today = datetime.now(timezone.utc).date().isoformat()
            project_summaries = []
            for project in projects:
                project_name = project.get('name')
                if not project_name:
                    continue
                unavailable: Dict[str, Any] = {}
                if usage_failure:
                    unavailable['usage'] = usage_failure
                overview, overview_failure = self._optional_section(
                    state,
                    'analytics_overview',
                    {'project': project_name, 'days': days},
                )
                pages, pages_failure = self._optional_section(
                    state,
                    'analytics_pages',
                    {'project': project_name, 'type': 'entry', 'limit': 10},
                )
                events, events_failure = self._optional_section(
                    state,
                    'properties',
                    {'project': project_name, 'days': days},
                )
                insights, insights_failure = self._optional_section(
                    state,
                    'analytics_insights',
                    {'project': project_name, 'period': insight_period(days)},
                )
                if overview_failure:
                    unavailable['stats'] = overview_failure
                if pages_failure:
                    unavailable['pages'] = pages_failure
                if events_failure:
                    unavailable['events'] = events_failure
                if insights_failure:
                    unavailable['insights'] = insights_failure
                shell = project_shell(project, today_event_count(overview if isinstance(overview, dict) else {}, today))
                project_summaries.append({
                    'selectedProject': {
                        'id': project.get('id'),
                        'name': project_name,
                        'allowedOrigins': project.get('allowed_origins'),
                    },
                    'project': shell,
                    'usage': None if usage_failure else usage_payload(account_usage if isinstance(account_usage, dict) else {}, shell['usage_today']),
                    'stats': None if overview_failure else overview_to_stats(overview if isinstance(overview, dict) else {}),
                    'pages': None if pages_failure else pages_payload(pages if isinstance(pages, dict) else {}),
                    'events': None if events_failure else events_payload(events if isinstance(events, dict) else {}),
                    'insights': None if insights_failure else insights_payload(insights if isinstance(insights, dict) else {}),
                    'unavailableSections': unavailable,
                })
            self.save_state(state)
            return {
                'days': days,
                'projects': project_summaries,
            }

    def _expire_pending(self, state: Dict[str, Any]) -> bool:
        pending = state['auth'].get('pendingAuthRequest') or {}
        expires_at = pending.get('expiresAt')
        if not pending or expires_at in (None, '') or self._now() <= float(expires_at):
            return False
        state['auth']['pendingAuthRequest'] = None
        state['auth']['status'] = 'signed_out'
        state['auth']['connected'] = False
        state['auth']['lastError'] = PENDING_EXPIRED_MESSAGE
        self.save_state(state)
        return True

    def _prepare_state(self) -> Dict[str, Any]:
        state = self.load_state()
        if self._migrate_legacy(state):
            self.save_state(state)
        return state

    def _migrate_legacy(self, state: Dict[str, Any]) -> bool:
        auth = state['auth']
        if not _is_legacy_auth(auth):
            return False
        preserved_oauth = auth.get('oauth') if isinstance(auth.get('oauth'), dict) and auth['oauth'].get('clientId') else None
        selected_error = LEGACY_REAUTH_MESSAGE
        auth.clear()
        auth.update(_empty_state()['auth'])
        auth['oauth'] = preserved_oauth
        auth['lastError'] = selected_error
        auth['migrationRequired'] = True
        auth['status'] = 'signed_out'
        self._mcp = None
        return True

    def _complete_oauth_code_locked(self, code: str, oauth_state: str) -> Dict[str, Any]:
        state = self._prepare_state()
        pending = state['auth'].get('pendingAuthRequest') or {}
        if not pending:
            if _session_is_connected(state['auth']):
                projects = self._list_projects(state)
                self.save_state(state)
                return self._normalize_status(state, projects)
            raise RuntimeError('No pending auth request')
        presented = str(oauth_state or '').strip()
        expected = str(pending.get('authRequestId') or '').strip()
        if not presented or presented != expected:
            raise RuntimeError(MISSING_OAUTH_STATE_MESSAGE if not presented else 'Unknown auth request')
        if self._expire_pending(state):
            raise RuntimeError(PENDING_EXPIRED_MESSAGE)
        if not code:
            raise RuntimeError('Missing authorization code')
        try:
            token = exchange_authorization_code(
                token_endpoint=pending['tokenEndpoint'],
                client_id=pending['clientId'],
                code=code,
                code_verifier=pending['codeVerifier'],
                redirect_uri=pending['redirectUri'],
                resource=pending['resource'],
                client_secret=pending.get('clientSecret'),
                opener=self.opener,
            )
        except AgentAnalyticsAPIError as exc:
            state['auth']['lastError'] = str(exc)
            self.save_state(state)
            raise
        self._store_token(state, token)
        state['auth'].update({
            'status': 'connected',
            'connected': True,
            'pendingAuthRequest': None,
            'lastError': None,
            'migrationRequired': False,
        })
        self._mcp = None
        try:
            self._hydrate_account(state)
        except AgentAnalyticsAPIError:
            pass
        projects: list = []
        try:
            projects = self._list_projects(state)
        except AgentAnalyticsAPIError:
            projects = []
        self.save_state(state)
        return self._normalize_status(state, projects)

    def _hydrate_account(self, state: Dict[str, Any]) -> None:
        info = self._call_tool(state, 'session_info', {})
        limits = self._call_tool(state, 'get_agent_analytics_usage_limits', {})
        if isinstance(limits, dict) and limits.get('tier'):
            state['auth']['tier'] = limits.get('tier')
        session = info if isinstance(info, dict) else {}
        state['auth']['accountSummary'] = {
            'id': None,
            'email': None,
            'level': session.get('level'),
            'scopes': session.get('scopes'),
        }

    def _list_projects(self, state: Dict[str, Any]) -> list:
        if not state['auth'].get('accessToken'):
            return []
        data = self._call_tool(state, 'list_projects', {})
        if isinstance(data, dict):
            if isinstance(data.get('tier'), str) and not state['auth'].get('tier'):
                state['auth']['tier'] = data.get('tier')
            projects = data.get('projects') or []
            return projects if isinstance(projects, list) else []
        if isinstance(data, list):
            return data
        return []

    def _optional_section(self, state: Dict[str, Any], tool: str, arguments: Dict[str, Any]):
        try:
            return self._call_tool(state, tool, arguments), None
        except AgentAnalyticsAPIError as exc:
            if exc.status_code == 403 and exc.error_code == 'PRO_REQUIRED':
                return None, {'status': exc.status_code, 'code': exc.error_code}
            raise

    def _call_tool(self, state: Dict[str, Any], name: str, arguments: Dict[str, Any]) -> Any:
        self._ensure_fresh_token(state)
        try:
            return self._invoke(state, name, arguments)
        except McpUnauthorized:
            self._refresh(state)
            if not state['auth'].get('accessToken'):
                raise
            return self._invoke(state, name, arguments)

    def _invoke(self, state: Dict[str, Any], name: str, arguments: Dict[str, Any]) -> Any:
        try:
            return self._mcp_client(state).call_tool(name, arguments)
        except McpSessionExpired:
            self._mcp = None
            return self._mcp_client(state).call_tool(name, arguments)

    def _mcp_client(self, state: Dict[str, Any]) -> McpClient:
        token = state['auth'].get('accessToken') or ''
        if self._mcp is None or self._mcp.access_token != token or self._mcp.endpoint != self.mcp_url:
            self._mcp = McpClient(self.mcp_url, token, opener=self.opener)
        return self._mcp

    def _ensure_fresh_token(self, state: Dict[str, Any]) -> None:
        expires = state['auth'].get('accessExpiresAt')
        if expires is None:
            return
        if self._now() < float(expires) - REFRESH_SKEW_SECONDS:
            return
        self._refresh(state)

    def _refresh(self, state: Dict[str, Any]) -> None:
        auth = state['auth']
        oauth = auth.get('oauth') or {}
        refresh_token = auth.get('refreshToken')
        if not refresh_token or not oauth.get('tokenEndpoint') or not oauth.get('clientId'):
            self._clear_session(state, REAUTH_MESSAGE)
            raise AgentAnalyticsAPIError(401, 'AUTH_REQUIRED', REAUTH_MESSAGE)
        try:
            token = refresh_access_token(
                token_endpoint=oauth['tokenEndpoint'],
                client_id=oauth['clientId'],
                refresh_token=refresh_token,
                resource=oauth.get('resource') or self.mcp_url,
                client_secret=oauth.get('clientSecret'),
                opener=self.opener,
            )
        except AgentAnalyticsAPIError as exc:
            if exc.status_code in {400, 401} or exc.error_code in {'invalid_grant', 'invalid_token', 'invalid_client'}:
                self._clear_session(state, REAUTH_MESSAGE)
                self.save_state(state)
            raise
        self._store_token(state, token)
        self._mcp = None
        self.save_state(state)

    def _store_token(self, state: Dict[str, Any], token: Dict[str, Any]) -> None:
        auth = state['auth']
        auth['accessToken'] = token.get('access_token')
        if token.get('refresh_token'):
            auth['refreshToken'] = token.get('refresh_token')
        expires_in = token.get('expires_in')
        if expires_in in (None, ''):
            auth['accessExpiresAt'] = None
        else:
            auth['accessExpiresAt'] = int(self._now() + float(expires_in))
        auth['tokenType'] = token.get('token_type') or 'Bearer'
        auth['scope'] = token.get('scope')
        auth['authScheme'] = 'mcp_oauth'
        auth['connected'] = True

    def _clear_session(self, state: Dict[str, Any], message: str) -> None:
        oauth = state['auth'].get('oauth')
        state['auth'] = _empty_state()['auth']
        state['auth']['oauth'] = oauth
        state['auth']['lastError'] = message
        state['auth']['migrationRequired'] = False
        self._mcp = None

    def _ensure_client(self, state: Dict[str, Any], discovery: Dict[str, Any], redirect_uri: str) -> Dict[str, Any]:
        oauth = state['auth'].get('oauth') or {}
        redirect_uris = oauth.get('redirectUris') or []
        if (
            oauth.get('clientId')
            and redirect_uri in redirect_uris
            and oauth.get('tokenEndpoint') == discovery.get('token_endpoint')
        ):
            oauth['resource'] = discovery.get('resource') or oauth.get('resource')
            oauth['authorizationEndpoint'] = discovery.get('authorization_endpoint')
            state['auth']['oauth'] = oauth
            return oauth
        registration_endpoint = discovery.get('registration_endpoint')
        if not registration_endpoint:
            raise AgentAnalyticsAPIError(502, 'OAUTH_DISCOVERY', 'Authorization server does not advertise dynamic client registration.')
        registered = register_client(
            registration_endpoint,
            redirect_uri=redirect_uri,
            scopes=DEFAULT_SCOPES,
            opener=self.opener,
            client_name=CLIENT_NAME,
        )
        oauth = {
            'issuer': discovery.get('issuer'),
            'authorizationEndpoint': discovery.get('authorization_endpoint'),
            'tokenEndpoint': discovery.get('token_endpoint'),
            'registrationEndpoint': registration_endpoint,
            'resource': discovery.get('resource') or self.mcp_url,
            'clientId': registered.get('client_id'),
            'clientSecret': registered.get('client_secret'),
            'redirectUris': registered.get('redirect_uris') or [redirect_uri],
            'scopes': list(DEFAULT_SCOPES),
        }
        state['auth']['oauth'] = oauth
        return oauth

    def _open_callback(self, state: Dict[str, Any]) -> tuple:
        self._stop_callback_server()
        if self.callback_opener is not None:
            return self.callback_opener()
        ports = [PREFERRED_CALLBACK_PORT]
        for uri in (state['auth'].get('oauth') or {}).get('redirectUris') or []:
            port = _loopback_port(uri)
            if port and port not in ports:
                ports.append(port)
        ports.append(0)
        for port in ports:
            try:
                server = LoopbackOAuthServer(self, port=port)
                server.start()
            except OSError:
                continue
            self._callback_server = server
            return server.redirect_uri, 'callback'
        return f'http://127.0.0.1:{PREFERRED_CALLBACK_PORT}/callback', 'code'

    def _stop_callback_server(self) -> None:
        server = self._callback_server
        self._callback_server = None
        if server is not None:
            server.stop()

    def _normalize_status(self, state: Dict[str, Any], projects: Optional[list] = None) -> Dict[str, Any]:
        auth = state['auth']
        connected = _session_is_connected(auth)
        return {
            'auth': {
                'status': auth.get('status') or 'signed_out',
                'connected': connected,
                'accountSummary': auth.get('accountSummary'),
                'tier': auth.get('tier'),
                'pendingAuthRequest': _public_pending(auth.get('pendingAuthRequest')),
                'lastError': auth.get('lastError'),
                'migrationRequired': bool(auth.get('migrationRequired')),
            },
            'selectedProject': state.get('selectedProject'),
            'projects': projects or [],
        }

    def _now(self) -> float:
        return float(self.now())


def _session_is_connected(auth: Dict[str, Any]) -> bool:
    return auth.get('status') == 'connected' and auth.get('authScheme') == 'mcp_oauth' and bool(auth.get('accessToken'))


def _is_legacy_auth(auth: Dict[str, Any]) -> bool:
    if auth.get('authScheme') == 'mcp_oauth' and auth.get('accessToken') and not str(auth.get('accessToken')).startswith(('aas_', 'aak_')):
        return False
    token = str(auth.get('accessToken') or '')
    refresh = str(auth.get('refreshToken') or '')
    pending = auth.get('pendingAuthRequest') or {}
    if token.startswith(('aas_', 'aak_')) or refresh.startswith('aar_'):
        return True
    if pending.get('pollToken') or pending.get('completionMode') == 'poll':
        return True
    return bool(token) and auth.get('authScheme') != 'mcp_oauth'


def _public_pending(pending: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not pending:
        return None
    return {
        'authRequestId': pending.get('authRequestId'),
        'authorizeUrl': pending.get('authorizeUrl'),
        'expiresAt': pending.get('expiresAt'),
        'completionMode': pending.get('completionMode') or 'callback',
        'instructions': pending.get('instructions'),
        'redirectUri': pending.get('redirectUri'),
    }


def _loopback_port(uri: str) -> Optional[int]:
    parsed = urlparse(uri)
    if parsed.hostname not in {'127.0.0.1', 'localhost'}:
        return None
    return parsed.port


def _bounded_days(days: int) -> int:
    try:
        value = int(days)
    except (TypeError, ValueError):
        return 7
    if value < 1:
        return 7
    return min(value, 365)


def _unix_now() -> float:
    return datetime.now(timezone.utc).timestamp()


backend = AgentAnalyticsBackend()


def _auth_callback_page(*, title: str, message: str, status_code: int = 200, auto_close: bool = False) -> HTMLResponse:
    return HTMLResponse(callback_page(title=title, message=message, auto_close=auto_close), status_code=status_code)


@router.get('/status')
async def get_status() -> Dict[str, Any]:
    return backend.get_status()


@router.post('/auth/start')
async def start_auth() -> Dict[str, Any]:
    try:
        return backend.start_auth()
    except (RuntimeError, AgentAnalyticsAPIError) as exc:
        raise HTTPException(status_code=getattr(exc, 'status_code', 400) or 400, detail=str(exc)) from exc


@router.post('/auth/poll')
async def poll_auth() -> Dict[str, Any]:
    try:
        return backend.poll_auth()
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post('/auth/exchange')
async def exchange_auth(body: Dict[str, Any]) -> Dict[str, Any]:
    try:
        raw = body.get('callback_url') or body.get('code') or ''
        return backend.submit_authorization_code(str(raw), str(body.get('state') or ''))
    except AgentAnalyticsAPIError as exc:
        raise HTTPException(status_code=exc.status_code or 400, detail={'error': exc.error_code, 'message': str(exc)}) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get('/auth/callback')
async def auth_callback(
    code: str = '',
    state: str = '',
    error: str = '',
    error_description: str = '',
    request_id: str = '',
    exchange_code: str = '',
) -> HTMLResponse:
    if request_id or exchange_code:
        return _auth_callback_page(
            title='Login could not be completed',
            message='This approval link used the retired agent-session login. Return to Hermes and sign in again.',
            status_code=400,
        )
    if error:
        try:
            backend.fail_oauth(state, error, error_description)
        except RuntimeError:
            pass
        return _auth_callback_page(
            title='Login was not completed',
            message=error_description or 'Return to Hermes and start login again.',
            status_code=400,
        )
    try:
        backend.complete_oauth_code(code, state)
    except RuntimeError as exc:
        return _auth_callback_page(
            title='Login could not be completed',
            message=str(exc),
            status_code=400,
        )
    except AgentAnalyticsAPIError:
        return _auth_callback_page(
            title='Login could not be completed',
            message='Return to Hermes and start login again. This approval link is no longer valid.',
            status_code=400,
        )
    backend._stop_callback_server()
    return _auth_callback_page(
        title='Login complete',
        message='You can return to Hermes now. This window can close automatically.',
        auto_close=True,
    )


@router.post('/auth/disconnect')
async def disconnect() -> Dict[str, Any]:
    return backend.disconnect()


@router.post('/project/select')
async def select_project(body: Dict[str, Any]) -> Dict[str, Any]:
    try:
        return backend.select_project(str(body.get('project_id') or ''))
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get('/summary')
async def summary(days: int = 7) -> Dict[str, Any]:
    try:
        return backend.get_summary(days=days)
    except AgentAnalyticsAPIError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={'error': exc.error_code, 'message': str(exc)},
        ) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
