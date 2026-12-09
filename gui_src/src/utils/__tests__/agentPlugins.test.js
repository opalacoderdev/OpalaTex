import test from 'node:test';
import assert from 'node:assert/strict';

import { changePlugin, pluginAction, pluginStatus, removeShared, setSharing, sharingQuestion } from '../agentPlugins.js';

const t = (key, fallback, values = {}) => fallback.replace(/{{(\w+)}}/g, (_, name) => String(values[name] ?? ''));

function backend(status = 200, payload = { ok: true }) {
  const requests = [];
  const fetchImpl = async (url, options = {}) => {
    requests.push([options.method || 'GET', url, options.body ? JSON.parse(options.body) : undefined]);
    return { status, ok: status >= 200 && status < 300, json: async () => payload };
  };
  return { fetchImpl, requests };
}

const asking = (answer) => {
  const asked = [];
  return { asked, confirm: async (message, title) => { asked.push({ message, title }); return answer; } };
};

test('each plugin state has its words and its button', () => {
  const row = (state, extra = {}) => ({ id: 'claude', label: 'Claude Code', state, ...extra });
  assert.equal(pluginAction(row('missing')), 'install');
  assert.equal(pluginAction(row('different')), 'reinstall');
  assert.equal(pluginAction(row('installed')), 'remove');
  assert.equal(pluginAction(row('not_found')), null);
  assert.equal(pluginAction(row('unknown')), null);
  assert.match(pluginStatus(t, row('different', { reason: 'disabled' })), /disabled in Claude Code/);
  assert.match(pluginStatus(t, row('different', { reason: 'outdated' })), /out of date/);
  assert.equal(pluginStatus(t, row('unknown', { error: '`plugin list` failed: boom' })), '`plugin list` failed: boom');
});

test('a plugin changes only after the user agreed to the commands shown', async () => {
  const item = { id: 'antigravity', label: 'Antigravity CLI', state: 'missing',
    command_lines: ['agy plugin install /x'], remove_command_lines: ['agy plugin uninstall opalatex'] };
  const declined = backend();
  const no = asking(false);
  assert.equal(await changePlugin(item, 'install', { fetchImpl: declined.fetchImpl, confirm: no.confirm, t }), false);
  assert.deepEqual(declined.requests, []);
  assert.ok(no.asked[0].message.includes('agy plugin install /x'));

  const agreed = backend();
  const yes = asking(true);
  assert.equal(await changePlugin(item, 'remove', { fetchImpl: agreed.fetchImpl, confirm: yes.confirm, t }), true);
  assert.ok(yes.asked[0].message.includes('agy plugin uninstall opalatex'));
  assert.deepEqual(agreed.requests, [['POST', '/api/external-agents/plugins/uninstall', { agent: 'antigravity', consent: true }]]);
});

test('a failed change carries the backend\'s reason', async () => {
  const failing = backend(500, { error: '`plugin install` failed: boom' });
  const item = { id: 'claude', label: 'Claude Code', state: 'missing', command_lines: ['claude plugin install opalatex'] };
  await assert.rejects(changePlugin(item, 'install', { fetchImpl: failing.fetchImpl, confirm: asking(true).confirm, t }),
    /`plugin install` failed: boom/);
});

test('sharing says what goes to the cloud before it is turned on, and turns off without asking', async () => {
  const question = sharingQuestion(t);
  for (const said of ['Google Drive', 'Not copied', 'reasoning', 'Conversations and history', 'does not delete']) {
    assert.ok(question.includes(said), said);
  }
  const declined = backend();
  assert.equal(await setSharing(true, { fetchImpl: declined.fetchImpl, confirm: asking(false).confirm, t }), null);
  assert.deepEqual(declined.requests, []);

  const off = backend(200, { share: false, last_error: null });
  const ui = asking(true);
  assert.deepEqual(await setSharing(false, { fetchImpl: off.fetchImpl, confirm: ui.confirm, t }), { share: false, last_error: null });
  assert.deepEqual(ui.asked, []);
  assert.deepEqual(off.requests, [['POST', '/api/settings/external-transcripts', { share: false }]]);
});

test('removing the shared copies asks first and names the project', async () => {
  const server = backend(200, { ok: true, removed: 3 });
  assert.equal(await removeShared('/p/thesis', { fetchImpl: server.fetchImpl, confirm: asking(true).confirm, t }), 3);
  assert.deepEqual(server.requests, [['POST', '/api/settings/external-transcripts/remove', { projectPath: '/p/thesis' }]]);
  assert.equal(await removeShared('/p/thesis', { fetchImpl: backend().fetchImpl, confirm: asking(false).confirm, t }), null);
});
