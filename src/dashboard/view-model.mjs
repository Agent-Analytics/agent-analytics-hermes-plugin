export function derivePluginView(status = {}) {
  const auth = status.auth || {};
  if (auth.pendingAuthRequest) return 'pending';
  if (!auth.connected) return 'login';
  return 'ready';
}

export function parseAuthorizationCode(value) {
  const text = String(value || '').trim();
  if (!text) return { code: '', state: '' };
  const queryText = text.includes('://')
    ? (() => {
        try {
          return new URL(text).search.replace(/^\?/, '');
        } catch {
          return '';
        }
      })()
    : text.replace(/^\?/, '');
  if (queryText.includes('=')) {
    const params = new URLSearchParams(queryText);
    return {
      code: params.get('code') || '',
      state: params.get('state') || '',
    };
  }
  return { code: text, state: '' };
}

export function normalizeProjects(projects = []) {
  return (Array.isArray(projects) ? projects : []).map((project) => ({
    id: String(project.id || ''),
    name: String(project.name || ''),
    label: String(project.name || ''),
    allowedOrigins: Array.isArray(project.allowed_origins)
      ? project.allowed_origins
      : project.allowed_origins === '*'
        ? ['*']
        : String(project.allowed_origins || '')
            .split(',')
            .map((value) => value.trim())
            .filter(Boolean),
  }));
}
