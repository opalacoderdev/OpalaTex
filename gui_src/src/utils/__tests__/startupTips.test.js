import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import { STARTUP_TIP_IDS, startupTipsEnabled, stepTip, tipIndex } from '../startupTips.js';

const locale = (name) => JSON.parse(
  readFileSync(new URL(`../../i18n/locales/${name}.json`, import.meta.url), 'utf8'),
);

test('the tips open at startup unless the user turned them off', () => {
  assert.equal(startupTipsEnabled(null), true);
  assert.equal(startupTipsEnabled(undefined), true);
  assert.equal(startupTipsEnabled('true'), true);
  assert.equal(startupTipsEnabled('false'), false);
  assert.equal(startupTipsEnabled(' FALSE '), false);
});

test('a stored index wraps into the list', () => {
  assert.equal(tipIndex(null, 5), 0);
  assert.equal(tipIndex('3', 5), 3);
  assert.equal(tipIndex('7', 5), 2);
  assert.equal(tipIndex('-1', 5), 4);
  assert.equal(tipIndex('junk', 5), 0);
  assert.equal(tipIndex('3', 0), 0);
});

test('stepping goes round at either end', () => {
  assert.equal(stepTip(4, 1, 5), 0);
  assert.equal(stepTip(0, -1, 5), 4);
  assert.equal(stepTip(2, 1, 5), 3);
});

test('a new installation opens on how to send feedback', () => {
  assert.equal(STARTUP_TIP_IDS[tipIndex(null)], 'feedback');
});

test('every tip has a title and a body in both languages', () => {
  for (const name of ['en', 'pt-BR']) {
    const tips = locale(name).startupTips.tips;
    for (const id of STARTUP_TIP_IDS) {
      assert.ok(tips[id]?.title, `${name}: ${id}.title`);
      assert.ok(tips[id]?.body, `${name}: ${id}.body`);
    }
    assert.deepEqual(Object.keys(tips).sort(), [...STARTUP_TIP_IDS].sort(), name);
  }
});
