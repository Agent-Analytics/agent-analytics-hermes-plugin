(() => {
  // src/dashboard/state-model.mjs
  function authPopupFeatures() {
    return "popup=yes,width=520,height=720,noopener,noreferrer";
  }

  // src/dashboard/summary-model.mjs
  function formatNumber(value) {
    if (value === null || value === void 0 || value === "") return "\u2014";
    return new Intl.NumberFormat("en-US").format(Number(value));
  }
  var PAID_ONLY_SECTIONS = {
    project: "Project details require a paid Agent Analytics plan.",
    usage: "Usage details require a paid Agent Analytics plan.",
    stats: "Visitor, event, and session metrics require a paid Agent Analytics plan.",
    pages: "Top Pages require a paid Agent Analytics plan.",
    events: "Top Events require a paid Agent Analytics plan.",
    insights: "Period insights require a paid Agent Analytics plan."
  };
  function getPaidOnlyNotice(section, unavailableSections = {}) {
    const failure = unavailableSections?.[section];
    if (failure?.status !== 403 || failure?.code !== "PRO_REQUIRED") return null;
    const text = PAID_ONLY_SECTIONS[section];
    if (!text) return null;
    return {
      text,
      href: "https://app.agentanalytics.sh/account/billing"
    };
  }
  function formatShortDate(date) {
    return new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", timeZone: "UTC" }).format(date);
  }
  function summarizeTimeframe(summary = {}, now = /* @__PURE__ */ new Date()) {
    const daysRaw = Number(summary?.days || 7);
    const days = Number.isFinite(daysRaw) && daysRaw > 0 ? Math.floor(daysRaw) : 7;
    const end = new Date(now);
    const start = new Date(end);
    start.setUTCDate(end.getUTCDate() - days);
    return {
      label: `Last ${days} days`,
      range: `${formatShortDate(start)} \u2013 ${formatShortDate(end)}`
    };
  }
  function summarizeProjectHeader(summary = {}) {
    const projectName = summary?.project?.project?.name || summary?.selectedProject?.name || "Selected project";
    const originsRaw = summary?.selectedProject?.allowedOrigins;
    const origins = Array.isArray(originsRaw) ? originsRaw : typeof originsRaw === "string" && originsRaw.trim() ? [originsRaw.trim()] : [];
    return {
      name: projectName,
      originsLabel: origins.length ? origins.join(", ") : "No allowed origins saved"
    };
  }
  function buildKpiCards(summary = {}) {
    const totals = summary?.stats?.totals || {};
    const sessions = summary?.stats?.sessions || {};
    const usageToday = summary?.project?.usage_today || {};
    const totalSessions = sessions.totalSessions ?? sessions.total_sessions ?? null;
    return [
      { label: "Visitors", value: formatNumber(totals.unique_users) },
      { label: "Events", value: formatNumber(totals.total_events) },
      { label: "Sessions", value: formatNumber(totalSessions) },
      { label: "Today", value: `${formatNumber(usageToday.event_count)} events \xB7 ${formatNumber(usageToday.read_count)} reads` }
    ];
  }

  // src/dashboard/theme-model.mjs
  var HERMES_THEME_TOKENS = {
    shellBg: "#041c1c",
    panelBg: "#0f2a2a",
    panelBorder: "#2a4a48",
    panelText: "#d7dfdc",
    panelTextMuted: "#9eb2ad",
    panelHeading: "#f5f6f5",
    kicker: "#0f9f5b",
    link: "#0f9f5b",
    metricVisitors: "#2bb8a7",
    metricEvents: "#8bc48d",
    metricSessions: "#1fa27f",
    metricToday: "#a5d6a7"
  };
  function readVar(style, name) {
    if (!style || !name) return "";
    const value = style.getPropertyValue(name);
    return typeof value === "string" ? value.trim() : "";
  }
  function firstNonEmpty(...values) {
    for (const value of values) {
      if (typeof value === "string" && value.trim()) return value.trim();
    }
    return "";
  }
  function resolveHermesThemeTokens(doc = globalThis.document) {
    if (!doc || !doc.documentElement || typeof globalThis.getComputedStyle !== "function") {
      return { ...HERMES_THEME_TOKENS };
    }
    const rootStyle = globalThis.getComputedStyle(doc.documentElement);
    const bodyStyle = doc.body ? globalThis.getComputedStyle(doc.body) : rootStyle;
    const accent = firstNonEmpty(readVar(rootStyle, "--accent"), HERMES_THEME_TOKENS.kicker);
    const border = firstNonEmpty(readVar(rootStyle, "--border"), HERMES_THEME_TOKENS.panelBorder);
    const shellBg = firstNonEmpty(bodyStyle.backgroundColor, readVar(rootStyle, "--background"), HERMES_THEME_TOKENS.shellBg);
    const text = firstNonEmpty(bodyStyle.color, HERMES_THEME_TOKENS.panelText);
    return {
      shellBg,
      panelBg: `color-mix(in srgb, ${shellBg} 84%, ${text} 16%)`,
      panelBorder: border,
      panelText: text,
      panelTextMuted: `color-mix(in srgb, ${text} 68%, transparent)`,
      panelHeading: text,
      kicker: accent,
      link: accent,
      metricVisitors: `color-mix(in srgb, ${accent} 74%, ${text} 26%)`,
      metricEvents: `color-mix(in srgb, ${accent} 70%, #f59e0b 30%)`,
      metricSessions: `color-mix(in srgb, ${accent} 86%, ${text} 14%)`,
      metricToday: `color-mix(in srgb, ${accent} 70%, #facc15 30%)`
    };
  }
  var heroBranding = {
    logoFile: "agent-analytics-wordmark-white-transparent.png",
    iconFile: "agent-analytics-icon-transparent.png",
    wordmark: "Agent Analytics",
    eyebrow: "Hermes dashboard plugin"
  };

  // src/dashboard/view-model.mjs
  function derivePluginView(status = {}) {
    const auth = status.auth || {};
    if (auth.pendingAuthRequest) return "pending";
    if (!auth.connected) return "login";
    return "ready";
  }
  function parseAuthorizationCode(value) {
    const text = String(value || "").trim();
    if (!text) return { code: "", state: "" };
    const queryText = text.includes("://") ? (() => {
      try {
        return new URL(text).search.replace(/^\?/, "");
      } catch {
        return "";
      }
    })() : text.replace(/^\?/, "");
    if (queryText.includes("=")) {
      const params = new URLSearchParams(queryText);
      return {
        code: params.get("code") || "",
        state: params.get("state") || ""
      };
    }
    return { code: text, state: "" };
  }

  // src/dashboard/telemetry.mjs
  var PLUGIN_SURFACE = "hermes_plugin";
  var PLUGIN_PREFIX = "hermes_plugin_";
  function getTracker() {
    if (typeof window === "undefined") return null;
    return typeof window.aa?.track === "function" ? window.aa.track : null;
  }
  function withHermesPluginPrefix(value) {
    const stringValue = String(value || "").trim();
    if (!stringValue) return "";
    return stringValue.startsWith(PLUGIN_PREFIX) ? stringValue : `${PLUGIN_PREFIX}${stringValue}`;
  }
  function track(event, properties = {}) {
    const tracker = getTracker();
    if (!tracker) return;
    tracker(event, {
      surface: PLUGIN_SURFACE,
      ...properties
    });
  }
  function trackHermesPluginImpression(id, properties = {}) {
    track("hermes_plugin_impression", {
      id: withHermesPluginPrefix(id),
      ...properties
    });
  }
  function trackHermesPluginFeature(feature, properties = {}) {
    track("hermes_plugin_feature_used", {
      feature: withHermesPluginPrefix(feature),
      ...properties
    });
  }
  function trackHermesPluginCta(id, properties = {}) {
    track("hermes_plugin_cta_click", {
      id: withHermesPluginPrefix(id),
      ...properties
    });
  }

  // src/dashboard/index.js
  (function() {
    const SDK = window.__HERMES_PLUGIN_SDK__;
    const { React } = SDK;
    const { useEffect, useState } = SDK.hooks;
    const { Card, CardHeader, CardTitle, CardContent, Button, Badge } = SDK.components;
    const STATUS_URL = "/api/plugins/agent-analytics/status";
    const SUMMARY_URL = "/api/plugins/agent-analytics/summary";
    const AUTH_START_URL = "/api/plugins/agent-analytics/auth/start";
    const AUTH_POLL_URL = "/api/plugins/agent-analytics/auth/poll";
    const AUTH_DISCONNECT_URL = "/api/plugins/agent-analytics/auth/disconnect";
    const AUTH_EXCHANGE_URL = "/api/plugins/agent-analytics/auth/exchange";
    const HERMES_SKILL_DOCS_URL = "https://docs.agentanalytics.sh/installation/hermes/";
    const LOGO_SRC = `/dashboard-plugins/agent-analytics/dist/${heroBranding.logoFile}`;
    const ICON_SRC = `/dashboard-plugins/agent-analytics/dist/${heroBranding.iconFile}`;
    function postJSON(url, body) {
      return SDK.fetchJSON(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body || {})
      });
    }
    function BrandLockup() {
      return React.createElement(
        "div",
        { className: "aa-hermes-brand-lockup" },
        React.createElement("img", {
          alt: `${heroBranding.wordmark} icon`,
          className: "aa-hermes-brand-icon",
          src: ICON_SRC
        }),
        React.createElement("img", {
          alt: heroBranding.wordmark,
          className: "aa-hermes-brand-image aa-hermes-brand-image-wordmark",
          src: LOGO_SRC
        })
      );
    }
    function EmptyState({ children, kicker, title, actions }) {
      return React.createElement(
        Card,
        { className: "aa-hermes-card aa-hermes-empty" },
        React.createElement(
          CardHeader,
          { className: "aa-hermes-header-row aa-hermes-header-row-top" },
          React.createElement(
            "div",
            { className: "aa-hermes-stack aa-hermes-stack-tight" },
            React.createElement("p", { className: "aa-hermes-kicker" }, kicker),
            React.createElement(CardTitle, { className: "aa-hermes-title" }, title)
          ),
          React.createElement(BrandLockup, null)
        ),
        React.createElement(
          CardContent,
          { className: "aa-hermes-stack" },
          children,
          actions ? React.createElement("div", { className: "aa-hermes-actions" }, actions) : null
        )
      );
    }
    function PaidOnlyNotice({ section, unavailableSections }) {
      const notice = getPaidOnlyNotice(section, unavailableSections);
      if (!notice) return null;
      return React.createElement(
        "p",
        { className: "aa-hermes-paid-notice", role: "note" },
        notice.text,
        " ",
        React.createElement("a", {
          className: "aa-hermes-doc-link",
          href: notice.href,
          target: "_blank",
          rel: "noreferrer"
        }, "Upgrade")
      );
    }
    function SummaryView({ summary, onRefresh, accountEmail, accountTier, onDisconnect }) {
      const timeframe = summarizeTimeframe(summary);
      const projectSummaries = Array.isArray(summary.projects) ? summary.projects : [];
      return React.createElement(
        "div",
        { className: "aa-hermes-stack aa-hermes-plugin" },
        React.createElement(
          Card,
          { className: "aa-hermes-card aa-hermes-card-hero" },
          React.createElement(
            CardHeader,
            { className: "aa-hermes-header-row" },
            React.createElement(
              "div",
              { className: "aa-hermes-stack" },
              React.createElement(BrandLockup, null),
              React.createElement(
                "div",
                { className: "aa-hermes-stack aa-hermes-stack-tight" },
                React.createElement(
                  "div",
                  { className: "aa-hermes-timeframe" },
                  React.createElement("span", { className: "aa-hermes-timeframe-label" }, timeframe.label),
                  React.createElement("span", { className: "aa-hermes-timeframe-range" }, timeframe.range)
                )
              )
            ),
            React.createElement(
              "div",
              { className: "aa-hermes-account-row aa-hermes-account-row-hero" },
              React.createElement("span", { className: "aa-hermes-muted aa-hermes-account-email" }, accountEmail || "Connected"),
              React.createElement(Badge, { variant: "outline", className: "aa-hermes-badge" }, accountTier || "connected"),
              React.createElement(Button, { className: "aa-hermes-button aa-hermes-button-light", onClick: onDisconnect }, "Disconnect"),
              React.createElement(Button, { className: "aa-hermes-button aa-hermes-button-light", onClick: onRefresh }, "Refresh")
            )
          )
        ),
        projectSummaries.length ? React.createElement(
          "div",
          { className: "aa-hermes-grid aa-hermes-grid-projects" },
          projectSummaries.map((projectSummary, index) => {
            const header = summarizeProjectHeader(projectSummary);
            const kpis = buildKpiCards(projectSummary);
            const topEvents = ((projectSummary.stats || {}).events || []).slice(0, 4);
            const topPages = ((projectSummary.pages || {}).entry_pages || (projectSummary.pages || {}).rows || (projectSummary.pages || {}).pages || []).slice(0, 4);
            const insightMetrics = Object.entries((projectSummary.insights || {}).metrics || {}).slice(0, 4);
            const unavailableSections = projectSummary.unavailableSections || {};
            return React.createElement(
              Card,
              { className: "aa-hermes-card", key: `${header.name}-${index}` },
              React.createElement(
                CardHeader,
                { className: "aa-hermes-stack aa-hermes-stack-tight" },
                React.createElement(CardTitle, { className: "aa-hermes-subtitle" }, header.name),
                React.createElement("span", { className: "aa-hermes-muted" }, header.originsLabel)
              ),
              React.createElement(
                CardContent,
                { className: "aa-hermes-stack" },
                ["project", "usage", "stats"].map((section) => getPaidOnlyNotice(section, unavailableSections) ? React.createElement(PaidOnlyNotice, { key: section, section, unavailableSections }) : null),
                React.createElement(
                  "div",
                  { className: "aa-hermes-grid aa-hermes-grid-kpis" },
                  kpis.map((card) => {
                    const metricClass = `aa-hermes-kpi aa-hermes-kpi-${String(card.label || "").toLowerCase()}`;
                    return React.createElement(
                      "div",
                      { className: metricClass, key: `${header.name}-${card.label}` },
                      React.createElement("span", { className: "aa-hermes-label" }, card.label),
                      React.createElement("strong", null, card.value)
                    );
                  })
                ),
                React.createElement(
                  "div",
                  { className: "aa-hermes-grid aa-hermes-grid-panels" },
                  React.createElement(
                    Card,
                    { className: "aa-hermes-card" },
                    React.createElement(CardHeader, null, React.createElement(CardTitle, { className: "aa-hermes-subtitle" }, "Top Pages")),
                    React.createElement(
                      CardContent,
                      { className: "aa-hermes-stack aa-hermes-stack-tight" },
                      topPages.length ? topPages.map((row, rowIndex) => React.createElement(
                        "div",
                        { className: "aa-hermes-list-row", key: `${row.path || row.page || "page"}-${rowIndex}` },
                        React.createElement("span", null, row.path || row.page || "(unknown)"),
                        React.createElement("strong", null, String(row.sessions ?? row.visitors ?? row.count ?? "\u2014"))
                      )) : getPaidOnlyNotice("pages", unavailableSections) ? React.createElement(PaidOnlyNotice, { section: "pages", unavailableSections }) : React.createElement("p", { className: "aa-hermes-muted" }, "No page data yet.")
                    )
                  ),
                  React.createElement(
                    Card,
                    { className: "aa-hermes-card" },
                    React.createElement(CardHeader, null, React.createElement(CardTitle, { className: "aa-hermes-subtitle" }, "Top Events")),
                    React.createElement(
                      CardContent,
                      { className: "aa-hermes-stack aa-hermes-stack-tight" },
                      topEvents.length ? topEvents.map((row, rowIndex) => React.createElement(
                        "div",
                        { className: "aa-hermes-list-row", key: `${row.event || "event"}-${rowIndex}` },
                        React.createElement("span", null, row.event || "(unknown)"),
                        React.createElement("strong", null, String(row.count || 0))
                      )) : React.createElement("p", { className: "aa-hermes-muted" }, "No event data yet.")
                    )
                  ),
                  React.createElement(
                    Card,
                    { className: "aa-hermes-card" },
                    React.createElement(CardHeader, null, React.createElement(CardTitle, { className: "aa-hermes-subtitle" }, "Period Insights")),
                    React.createElement(
                      CardContent,
                      { className: "aa-hermes-stack aa-hermes-stack-tight" },
                      insightMetrics.length ? React.createElement(
                        React.Fragment,
                        null,
                        React.createElement("p", { className: "aa-hermes-muted" }, `Trend: ${(projectSummary.insights || {}).trend || "not reported"}`),
                        insightMetrics.map(([metric, values]) => React.createElement(
                          "div",
                          { className: "aa-hermes-list-row", key: metric },
                          React.createElement("span", null, metric.replaceAll("_", " ")),
                          React.createElement("strong", null, String(values && values.current != null ? values.current : "\u2014"))
                        ))
                      ) : getPaidOnlyNotice("insights", unavailableSections) ? React.createElement(PaidOnlyNotice, { section: "insights", unavailableSections }) : React.createElement("p", { className: "aa-hermes-muted" }, "No insight data yet.")
                    )
                  )
                )
              )
            );
          })
        ) : React.createElement(
          Card,
          { className: "aa-hermes-card" },
          React.createElement(
            CardContent,
            { className: "aa-hermes-stack" },
            React.createElement("p", { className: "aa-hermes-muted" }, "No projects found for this account.")
          )
        )
      );
    }
    function AgentAnalyticsPage() {
      const [status, setStatus] = useState(null);
      const [summary, setSummary] = useState(null);
      const [error, setError] = useState("");
      const [loadingStatus, setLoadingStatus] = useState(true);
      const [loadingSummary, setLoadingSummary] = useState(false);
      const [callbackCode, setCallbackCode] = useState("");
      const view = derivePluginView(status || {});
      const telemetryView = loadingStatus && !status ? "loading_status" : view;
      useEffect(function() {
        trackHermesPluginImpression(`view_${telemetryView}`, {
          connected: Boolean(status && status.auth && status.auth.connected)
        });
      }, [telemetryView]);
      useEffect(function() {
        if (!summary) return;
        trackHermesPluginFeature("summary_loaded", {
          projectCount: Array.isArray(summary.projects) ? summary.projects.length : 0
        });
      }, [summary]);
      useEffect(function() {
        const tokens = resolveHermesThemeTokens(document);
        document.documentElement.style.setProperty("--aa-hermes-shell-bg", tokens.shellBg || HERMES_THEME_TOKENS.shellBg);
        document.documentElement.style.setProperty("--aa-hermes-panel-bg", tokens.panelBg || HERMES_THEME_TOKENS.panelBg);
        document.documentElement.style.setProperty("--aa-hermes-panel-border", tokens.panelBorder || HERMES_THEME_TOKENS.panelBorder);
        document.documentElement.style.setProperty("--aa-hermes-panel-text", tokens.panelText || HERMES_THEME_TOKENS.panelText);
        document.documentElement.style.setProperty("--aa-hermes-panel-text-muted", tokens.panelTextMuted || HERMES_THEME_TOKENS.panelTextMuted);
        document.documentElement.style.setProperty("--aa-hermes-panel-heading", tokens.panelHeading || HERMES_THEME_TOKENS.panelHeading);
        document.documentElement.style.setProperty("--aa-hermes-kicker", tokens.kicker || HERMES_THEME_TOKENS.kicker);
        document.documentElement.style.setProperty("--aa-hermes-link", tokens.link || HERMES_THEME_TOKENS.link);
        document.documentElement.style.setProperty("--aa-hermes-metric-visitors", tokens.metricVisitors || HERMES_THEME_TOKENS.metricVisitors);
        document.documentElement.style.setProperty("--aa-hermes-metric-events", tokens.metricEvents || HERMES_THEME_TOKENS.metricEvents);
        document.documentElement.style.setProperty("--aa-hermes-metric-sessions", tokens.metricSessions || HERMES_THEME_TOKENS.metricSessions);
        document.documentElement.style.setProperty("--aa-hermes-metric-today", tokens.metricToday || HERMES_THEME_TOKENS.metricToday);
        return function cleanup() {
          document.documentElement.style.removeProperty("--aa-hermes-shell-bg");
          document.documentElement.style.removeProperty("--aa-hermes-panel-bg");
          document.documentElement.style.removeProperty("--aa-hermes-panel-border");
          document.documentElement.style.removeProperty("--aa-hermes-panel-text");
          document.documentElement.style.removeProperty("--aa-hermes-panel-text-muted");
          document.documentElement.style.removeProperty("--aa-hermes-panel-heading");
          document.documentElement.style.removeProperty("--aa-hermes-kicker");
          document.documentElement.style.removeProperty("--aa-hermes-link");
          document.documentElement.style.removeProperty("--aa-hermes-metric-visitors");
          document.documentElement.style.removeProperty("--aa-hermes-metric-events");
          document.documentElement.style.removeProperty("--aa-hermes-metric-sessions");
          document.documentElement.style.removeProperty("--aa-hermes-metric-today");
        };
      }, []);
      function loadStatus() {
        setLoadingStatus(true);
        setError("");
        return SDK.fetchJSON(STATUS_URL).then((data) => setStatus(data)).catch((err) => setError(err.message || "Failed to load Agent Analytics plugin status.")).finally(() => setLoadingStatus(false));
      }
      function loadSummary() {
        setLoadingSummary(true);
        setError("");
        return SDK.fetchJSON(SUMMARY_URL).then((data) => setSummary(data)).catch((err) => setError(err.message || "Failed to load project summary.")).finally(() => setLoadingSummary(false));
      }
      useEffect(function() {
        loadStatus();
      }, []);
      useEffect(function() {
        if (!status) return void 0;
        if (derivePluginView(status) === "pending") {
          const interval = setInterval(function() {
            postJSON(AUTH_POLL_URL, {}).then((data) => setStatus(data)).catch(() => {
            });
          }, 2500);
          return function cleanup() {
            clearInterval(interval);
          };
        }
        return void 0;
      }, [status]);
      useEffect(function() {
        if (!status) return;
        if (derivePluginView(status) === "ready") {
          loadSummary();
        } else {
          setSummary(null);
        }
      }, [status && status.auth && status.auth.connected ? "connected" : "signed_out"]);
      function handleStartAuth(trackTelemetry = true) {
        if (trackTelemetry) {
          trackHermesPluginCta("sign_in", { view });
        }
        setError("");
        postJSON(AUTH_START_URL, {}).then((data) => {
          setStatus(data);
          const authorizeUrl = data && data.auth && data.auth.pendingAuthRequest && data.auth.pendingAuthRequest.authorizeUrl;
          if (authorizeUrl) window.open(authorizeUrl, "agent_analytics_auth", authPopupFeatures());
        }).catch((err) => setError(err.message || "Failed to start login."));
      }
      function handleRefreshStatus() {
        trackHermesPluginCta("refresh_status", { view });
        return loadStatus();
      }
      function handleRefreshSummary() {
        trackHermesPluginCta("refresh_data", { view });
        return loadSummary();
      }
      function handleDisconnect(trackTelemetry = true) {
        if (trackTelemetry) {
          trackHermesPluginCta("disconnect", { view });
        }
        postJSON(AUTH_DISCONNECT_URL, {}).then((data) => setStatus(data)).catch((err) => setError(err.message || "Failed to disconnect."));
      }
      function handleStartOver() {
        trackHermesPluginCta("start_over", { view });
        handleDisconnect(false);
        setTimeout(function() {
          handleStartAuth(false);
        }, 150);
      }
      function handleStartSetup() {
        trackHermesPluginCta("start_setup", { view });
      }
      let codeSubmitLock = false;
      function handleSubmitCode() {
        if (codeSubmitLock) return;
        const parsed = parseAuthorizationCode(callbackCode);
        if (!parsed.code) {
          setError("Paste the callback URL from the browser address bar.");
          return;
        }
        codeSubmitLock = true;
        trackHermesPluginCta("submit_callback_code", { view });
        setError("");
        postJSON(AUTH_EXCHANGE_URL, { code: parsed.code, state: parsed.state }).then((data) => {
          setCallbackCode("");
          setStatus(data);
        }).catch((err) => setError(err.message || "Could not finish login from that callback URL.")).finally(() => {
          codeSubmitLock = false;
        });
      }
      function handleOpenApprovalPage() {
        trackHermesPluginCta("open_approval_page", { view });
      }
      if (loadingStatus && !status) {
        return React.createElement(
          "div",
          { className: "aa-hermes-stack aa-hermes-plugin" },
          React.createElement(
            Card,
            { className: "aa-hermes-card" },
            React.createElement(
              CardContent,
              { className: "aa-hermes-stack" },
              React.createElement("p", { className: "aa-hermes-muted" }, "Loading account status\u2026")
            )
          )
        );
      }
      return React.createElement(
        "div",
        { className: "aa-hermes-stack aa-hermes-plugin" },
        error ? React.createElement("div", { className: "aa-hermes-error" }, error) : null,
        view === "login" ? React.createElement(
          Card,
          { className: "aa-hermes-card aa-hermes-empty" },
          React.createElement(
            CardContent,
            { className: "aa-hermes-stack aa-hermes-login-shell" },
            React.createElement(
              "div",
              { className: "aa-hermes-stack aa-hermes-stack-tight aa-hermes-login-hero" },
              React.createElement(BrandLockup, null),
              React.createElement(CardTitle, { className: "aa-hermes-title" }, "Link your Agent Analytics workspace")
            ),
            status && status.auth && status.auth.lastError ? React.createElement("p", { className: "aa-hermes-error", role: "alert" }, status.auth.lastError) : null,
            React.createElement("p", { className: "aa-hermes-muted aa-hermes-login-note" }, "Agent Analytics opens a hosted sign-in page in your browser. After approval, this dashboard updates automatically."),
            React.createElement(
              "div",
              { className: "aa-hermes-path-grid" },
              React.createElement(
                "div",
                { className: "aa-hermes-path-card" },
                React.createElement("p", { className: "aa-hermes-label" }, "I already have an account"),
                React.createElement("p", { className: "aa-hermes-muted" }, "Sign in and connect your existing workspace."),
                React.createElement(Button, { className: "aa-hermes-button", key: "login", onClick: handleStartAuth }, "Sign in")
              ),
              React.createElement(
                "div",
                { className: "aa-hermes-path-card" },
                React.createElement("p", { className: "aa-hermes-label" }, "I am new to Agent Analytics"),
                React.createElement("p", { className: "aa-hermes-muted" }, "Run setup first, then come back here to connect."),
                React.createElement("a", { className: "aa-hermes-button aa-hermes-button-secondary aa-hermes-link-button", href: HERMES_SKILL_DOCS_URL, key: "docs", target: "_blank", rel: "noreferrer", onClick: handleStartSetup }, "Start setup")
              )
            )
          )
        ) : null,
        view === "pending" ? React.createElement(
          EmptyState,
          {
            kicker: "Hosted approval pending",
            title: "Finish login on Agent Analytics",
            actions: [
              React.createElement(Button, { className: "aa-hermes-button aa-hermes-button-light", key: "refresh", onClick: handleRefreshStatus }, "Refresh status"),
              React.createElement(Button, { className: "aa-hermes-button", key: "restart", onClick: handleStartOver }, "Start over")
            ]
          },
          React.createElement("p", { className: "aa-hermes-muted" }, status && status.auth && status.auth.pendingAuthRequest && status.auth.pendingAuthRequest.instructions || "Complete approval on the hosted Agent Analytics page. This dashboard keeps polling and updates automatically when login is approved."),
          status && status.auth && status.auth.pendingAuthRequest && status.auth.pendingAuthRequest.authorizeUrl ? React.createElement("a", { className: "aa-hermes-doc-link", href: status.auth.pendingAuthRequest.authorizeUrl, target: "_blank", rel: "noreferrer", onClick: handleOpenApprovalPage }, "Open hosted approval page") : null,
          React.createElement(
            "form",
            {
              className: "aa-hermes-code-form",
              onSubmit: function(event) {
                event.preventDefault();
                handleSubmitCode();
              }
            },
            React.createElement("label", { className: "aa-hermes-label", htmlFor: "aa-hermes-oauth-code" }, "Callback URL or code"),
            React.createElement("input", {
              id: "aa-hermes-oauth-code",
              className: "aa-hermes-code-input",
              value: callbackCode,
              autoComplete: "off",
              spellCheck: "false",
              onKeyDown: function(event) {
                if (event.key === "Enter") {
                  event.preventDefault();
                  handleSubmitCode();
                }
              },
              onChange: function(event) {
                setCallbackCode(event.target.value);
              }
            }),
            React.createElement(Button, {
              className: "aa-hermes-button",
              type: "button",
              key: "finish-login",
              onClick: handleSubmitCode
            }, "Finish login")
          )
        ) : null,
        view === "ready" ? loadingSummary && !summary ? React.createElement(
          Card,
          { className: "aa-hermes-card" },
          React.createElement(
            CardContent,
            { className: "aa-hermes-stack" },
            React.createElement("p", { className: "aa-hermes-muted" }, "Loading project summaries\u2026")
          )
        ) : React.createElement(SummaryView, {
          summary: summary || {},
          onRefresh: handleRefreshSummary,
          accountEmail: status && status.auth && status.auth.accountSummary ? status.auth.accountSummary.email : "",
          accountTier: status && status.auth ? status.auth.tier : "",
          onDisconnect: handleDisconnect
        }) : null
      );
    }
    window.__HERMES_PLUGINS__.register("agent-analytics", AgentAnalyticsPage);
  })();
})();
