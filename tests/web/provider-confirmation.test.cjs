const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../../src/local_meeting_ai/web/static/js/app.js'), 'utf8');
const apiSource = source.slice(source.indexOf('  async function api('), source.indexOf('  function escapeHTML('));
function load(fetch, confirm) {
  const context = vm.createContext({ fetch, Headers, FormData, performance,
    timingLog() {}, performanceLogThresholdMs: Infinity, window: { confirm } });
  vm.runInContext(apiSource, context);
  return context.api;
}
const challenge = () => Response.json({ detail: 'Confirm https://provider.example/v1',
  confirmation_token: 'one-use-token' }, { status: 409 });

test('destination is shown before replaying the identical settings with its token', async () => {
  const calls = [];
  const api = load(async (url, options) => {
    calls.push({ url, body: options.body, token: options.headers.get('X-Provider-Confirmation') });
    return calls.length === 1 ? challenge() : Response.json({ saved: true });
  }, message => {
    assert.match(message, /https:\/\/provider.example\/v1/);
    assert.equal(calls.length, 1);
    return true;
  });
  assert.equal((await api('/api/settings', { method: 'PUT', body: '{"summary_engine":{}}' })).saved, true);
  assert.equal(calls[0].token, null);
  assert.equal(calls[1].token, 'one-use-token');
  assert.equal(calls[0].body, calls[1].body);
});

test('cancellation never sends a confirming request', async () => {
  let calls = 0;
  const api = load(async () => { calls++; return challenge(); }, () => false);
  await assert.rejects(api('/api/settings', { method: 'PUT' }), /cancelled/);
  assert.equal(calls, 1);
});

test('an expired or conflicting confirmation does not prompt or retry indefinitely', async () => {
  let calls = 0, prompts = 0;
  const api = load(async () => { calls++; return challenge(); }, () => { prompts++; return true; });
  await assert.rejects(api('/api/settings', { method: 'PUT' }), /Confirm/);
  assert.equal(calls, 2);
  assert.equal(prompts, 1);
});
