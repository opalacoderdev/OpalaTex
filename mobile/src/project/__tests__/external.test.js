import test from 'node:test';
import assert from 'node:assert/strict';
import { isExternalTranscriptPath, validateExternal, withToolLines } from '../external.js';

test('only the files of the external folder are agent conversations', () => {
  assert.equal(isExternalTranscriptPath('.opalatex/session/external/claude-1.json'), true);
  assert.equal(isExternalTranscriptPath('.opalatex/session/external/.claude-1.json.tmp'), false);
  assert.equal(isExternalTranscriptPath('.opalatex/session/external/a/b.json'), false);
  assert.equal(isExternalTranscriptPath('.opalatex/session/devices/p.json'), false);
});

test('a document is checked before it is shown', () => {
  const doc = { version: 1, agent: 'claude', session: 's', messages: [] };
  assert.deepEqual(validateExternal(doc), { ok: true });
  assert.deepEqual(validateExternal({ ...doc, version: 2 }), { ok: false, reason: 'newer-format' });
  assert.deepEqual(validateExternal({ ...doc, messages: null }), { ok: false, reason: 'malformed' });
  assert.deepEqual(validateExternal([]), { ok: false, reason: 'malformed' });
  assert.deepEqual(validateExternal({ ...doc, version: 0 }), { ok: false, reason: 'malformed' });
});

test('a continued answer keeps its tool lines as text', () => {
  const message = { role: 'assistant', content: 'Done.', tools: ['Edit a.tex', 'Bash'] };
  assert.equal(withToolLines(message, 'Tools used:').content, 'Done.\n\nTools used:\n- Edit a.tex\n- Bash');
  assert.equal(withToolLines({ role: 'user', content: 'q', tools: [] }, 'x').content, 'q');
  assert.equal(withToolLines({ role: 'assistant', content: '', tools: ['Read'] }, 'T').content, 'T\n- Read');
});
