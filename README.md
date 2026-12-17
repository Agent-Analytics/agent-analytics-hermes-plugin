# Agent Analytics Hermes Plugin
<img width="1489" height="1056" alt="image" src="https://github.com/user-attachments/assets/5c619893-ae0b-425b-97f3-c65d1cbebc28" />

Dashboard-only read plugin for Hermes.

v0.2 scope:
- browser login for existing Agent Analytics accounts through MCP OAuth 2.1 + PKCE
- automatic refresh of expired access tokens
- project selection inside the Hermes dashboard
- read-only project summary, pages, events, and insights loaded from the hosted MCP server
- empty states that point users back to the Agent Analytics Hermes skill when setup is not done yet

Part of [agentanalytics.sh](https://agentanalytics.sh). The Agent Analytics skills for coding agents live in [Agent-Analytics/skills](https://github.com/Agent-Analytics/skills).

## Install in local Hermes

Install from GitHub with the Hermes plugin installer:

```bash
hermes plugins install Agent-Analytics/agent-analytics-hermes-plugin --enable
hermes dashboard
```

Update an existing install:

```bash
hermes plugins update agent-analytics
hermes dashboard
```

Clean reinstall:

```bash
rm -rf ~/.hermes/plugins/agent-analytics-hermes-plugin  # legacy install path, safe to remove
hermes plugins install Agent-Analytics/agent-analytics-hermes-plugin --force --enable
hermes dashboard
```

The plugin appears as a `Signals` item in the Hermes web dashboard's left sidebar, using a monochrome Agent Analytics logo as its menu icon.

## Sign in (0.2.0)

Version 0.2.0 talks to `https://mcp.agentanalytics.sh/mcp` instead of the retired `POST /agent-sessions/start` API. Existing installs that still have an agent-session token (`aas_` / `aar_`) are signed out once, with a note on the Signals tab. Choose **Sign in**, approve access in the browser, and the dashboard keeps polling until the connection is stored.

If the browser cannot reach the local callback, paste the full callback URL from the address bar into **Callback URL or code**. Access tokens refresh on their own; you do not sign in again every hour.

Details, including the tool mapping for each Signals section, are in [docs/hermes.md](docs/hermes.md).

## Free-plan dashboard limits

Free accounts retain the overview data the dashboard reads from project summary, usage, stats, and events. Agent Analytics' [rate-limit documentation](https://docs.agentanalytics.sh/reference/rate-limits/) describes free-tier overview access; Top Pages and Period Insights are paid-plan sections in this plugin. If either returns the API's `403 PRO_REQUIRED` response, the dashboard keeps the other sections visible and shows a billing link for the gated section. Authentication, network, and server errors are not treated as plan limits and remain errors.

The billing page is <https://app.agentanalytics.sh/account/billing>.

## Telemetry

This plugin includes telemetry. Usage of this plugin is reported to Agent Analytics so we can understand how the product is used and improve the experience.

## Development

```bash
npm install
npm test
npm run build
```
