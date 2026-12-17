import test from 'node:test';
import assert from 'node:assert/strict';

import { derivePluginView, normalizeProjects, parseAuthorizationCode } from '../../src/dashboard/view-model.mjs';

test('derivePluginView returns login when user is not connected', () => {
  assert.equal(
    derivePluginView({ auth: { connected: false, pendingAuthRequest: null }, selectedProject: null }),
    'login'
  );
});

test('derivePluginView returns pending while browser approval is in progress', () => {
  assert.equal(
    derivePluginView({ auth: { connected: false, pendingAuthRequest: { authRequestId: 'req_1' } }, selectedProject: null }),
    'pending'
  );
});

test('derivePluginView returns ready when connected without selected project', () => {
  assert.equal(
    derivePluginView({ auth: { connected: true, pendingAuthRequest: null }, selectedProject: null }),
    'ready'
  );
});

test('derivePluginView returns ready when connected with selected project', () => {
  assert.equal(
    derivePluginView({ auth: { connected: true, pendingAuthRequest: null }, selectedProject: { name: 'docs' } }),
    'ready'
  );
});

test('parseAuthorizationCode accepts a callback URL, a query string, or a bare code', () => {
  assert.deepEqual(
    parseAuthorizationCode('http://127.0.0.1:8734/callback?code=splendid-code&state=state-1'),
    { code: 'splendid-code', state: 'state-1' }
  );
  assert.deepEqual(parseAuthorizationCode('?code=from-query&state=state-2'), {
    code: 'from-query',
    state: 'state-2',
  });
  assert.deepEqual(parseAuthorizationCode('bare-code'), { code: 'bare-code', state: '' });
  assert.deepEqual(parseAuthorizationCode(''), { code: '', state: '' });
});

test('derivePluginView stays on login when a legacy session needs MCP sign-in', () => {
  assert.equal(
    derivePluginView({
      auth: {
        connected: false,
        pendingAuthRequest: null,
        migrationRequired: true,
        lastError: 'Sign in again to connect Hermes through MCP.',
      },
    }),
    'login'
  );
});

test('normalizeProjects keeps stable project labels and allowed origins', () => {
  assert.deepEqual(normalizeProjects([
    { id: 'proj_1', name: 'docs', allowed_origins: ['https://docs.agentanalytics.sh'] },
    { id: 'proj_2', name: 'site', allowed_origins: '*' }
  ]), [
    { id: 'proj_1', name: 'docs', label: 'docs', allowedOrigins: ['https://docs.agentanalytics.sh'] },
    { id: 'proj_2', name: 'site', label: 'site', allowedOrigins: ['*'] }
  ]);
});
