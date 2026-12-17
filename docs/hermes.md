# Hermes plugin and the hosted MCP server

The Hermes Signals tab is a read-only dashboard. Version 0.2.0 loads it from Agent Analytics' hosted MCP server instead of the legacy agent-session REST API.

| | |
| --- | --- |
| MCP endpoint | `https://mcp.agentanalytics.sh/mcp` |
| Transport | Streamable HTTP (JSON-RPC) |
| Authorization | OAuth 2.1, PKCE `S256`, public client |
| Plugin version | 0.2.0 |

`POST /agent-sessions/start` on `https://api.agentanalytics.sh` now returns HTTP 410 for non-MCP clients, and `X-API-Key` (`aak_*`) auth is discontinued. This plugin no longer calls that API.

## Sign-in

1. The plugin probes `https://mcp.agentanalytics.sh/mcp` without a token.
2. The 401 `WWW-Authenticate` header points at `/.well-known/oauth-protected-resource/mcp`.
3. That document names the authorization server. The plugin then reads `/.well-known/oauth-authorization-server`.
4. A public client is registered at `/register` (`token_endpoint_auth_method=none`) and reused when the same loopback redirect is still registered.
5. The browser opens `/authorize` with `response_type=code`, `code_challenge_method=S256`, and `resource=https://mcp.agentanalytics.sh/mcp`.
6. The loopback callback at `http://127.0.0.1:<port>/callback` exchanges the code at `/token`. The code verifier never leaves this computer.
7. If that port cannot be opened, the pending login switches to copy-paste. After approval, paste the callback URL (it contains `code=`) into the Signals tab. The same exchange runs.

Requested scopes are `account:read`, `projects:read`, and `analytics:read`.

Tokens are stored in `~/.hermes/state/agent-analytics-hermes-plugin.json` (or `$HERMES_HOME/state/`). The file is written with mode `0600`. The dashboard API does not return the access token, refresh token, or PKCE verifier.

## Refresh

Access tokens are refreshed with `grant_type=refresh_token` when they are within 60 seconds of `expires_in`, and again if a tool call returns 401. A rotated refresh token replaces the stored one. `invalid_grant` clears the session and asks for sign-in. A normal hour of use does not.

## Legacy sessions

A saved `aas_` / `aak_` access token, an `aar_` refresh token, or a pending agent-session poll (`pollToken`, `completionMode=poll`) is treated as a legacy login. The plugin drops those credentials, keeps the selected project and any OAuth client id, and sets `migrationRequired` with a short explanation. The Signals tab shows that message on the sign-in screen. It does not call `/agent-sessions/start`, `/poll`, or `/exchange`.

## Tool mapping

The plugin's own `/status`, `/summary`, and `/project/select` responses stay in the shape the Hermes UI already reads. MCP tool results are adapted onto that shape.

| Signals data | MCP tool | Dashboard fields |
| --- | --- | --- |
| Project list | `list_projects` | `projects[]`, `selectedProject` |
| Account tier | `get_agent_analytics_usage_limits` and `list_projects` | `auth.tier`, `usage.account` |
| Session level | `session_info` | `auth.accountSummary.level` |
| Visitors, events, sessions | `analytics_overview` | `stats.totals`, `stats.events`, `stats.sessions.totalSessions` |
| Today | today's `timeSeries` bucket from `analytics_overview` | `project.usage_today.event_count` |
| Top pages | `analytics_pages` (`type=entry`, `limit=10`) | `pages.entry_pages` |
| Event list | `properties` | `events.events` (Top Events on screen also reads `stats.events`) |
| Period insights | `analytics_insights` (`period` of `1d`, `7d`, `14d`, `30d`, or `90d`) | `insights.metrics`, `insights.trend` |

`analytics_pages`, `properties`, and `analytics_insights` can return `PRO_REQUIRED`. Those sections become `null` and `unavailableSections` records `{status: 403, code: "PRO_REQUIRED"}`. Overview data from `analytics_overview` stays visible, which is what free accounts are allowed to read. Other HTTP errors still fail the summary request.

Per-project "reads today" is not a field on these MCP tools. `usage_today.read_count` is `null`, and the Today card shows an em dash for reads.

## MCP calls

Each process keeps one Streamable HTTP session:

1. `initialize` (`protocolVersion` `2025-06-18`)
2. `notifications/initialized`
3. `tools/call`

Requests send `Authorization: Bearer`, `Accept: application/json, text/event-stream`, `MCP-Protocol-Version`, and `Mcp-Session-Id` after the server assigns one. JSON and `text/event-stream` responses are both accepted. A 404 on an existing session starts a new `initialize` and retries the tool once.

The client is Python standard library only. It sends `User-Agent: AgentAnalyticsHermesPlugin/0.2` because the hosted zone rejects the default urllib agent.
