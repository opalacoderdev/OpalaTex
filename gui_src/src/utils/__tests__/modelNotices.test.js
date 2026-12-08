import test from 'node:test';
import assert from 'node:assert/strict';

import { MODEL_NOTICES_EVENT, modelNoticesOf, reportModelNotices } from '../modelNotices.js';

test('modelNoticesOf keeps only non-empty strings', () => {
  assert.deepEqual(
    modelNoticesOf({ model_notices: ['uses x from agents.yaml', '', '  ', 3, null] }),
    ['uses x from agents.yaml'],
  );
});

test('modelNoticesOf is empty for a body without notices', () => {
  assert.deepEqual(modelNoticesOf(null), []);
  assert.deepEqual(modelNoticesOf({}), []);
  assert.deepEqual(modelNoticesOf({ model_notices: 'not a list' }), []);
});

test('reportModelNotices announces the notices to the window', () => {
  const target = new EventTarget();
  const seen = [];
  target.addEventListener(MODEL_NOTICES_EVENT, (event) => seen.push(event.detail.notices));

  const notices = reportModelNotices({ model_notices: ['the translation uses x'] }, target);

  assert.deepEqual(notices, ['the translation uses x']);
  assert.deepEqual(seen, [['the translation uses x']]);
});

test('reportModelNotices announces nothing when there is nothing to say', () => {
  const target = new EventTarget();
  let calls = 0;
  target.addEventListener(MODEL_NOTICES_EVENT, () => { calls += 1; });

  assert.deepEqual(reportModelNotices({ success: true }, target), []);
  assert.equal(calls, 0);
});
