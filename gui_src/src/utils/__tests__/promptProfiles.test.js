import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  PROMPT_PROFILES,
  contextBelowProfileMinimum,
  effectiveContextWindow,
  normalizePromptProfile,
} from '../promptProfiles.js';

const MIN = { full: 32768, light: 32768, tiny: 8192 };

test('offers the three profiles in order', () => {
  assert.deepEqual(PROMPT_PROFILES, ['full', 'light', 'tiny']);
});

test('normalizes unknown profiles to full', () => {
  assert.equal(normalizePromptProfile('TINY'), 'tiny');
  assert.equal(normalizePromptProfile(''), 'full');
  assert.equal(normalizePromptProfile('huge'), 'full');
});

test('an explicit num_ctx wins over Auto', () => {
  assert.equal(effectiveContextWindow('18000', 8192), 18000);
  assert.equal(effectiveContextWindow('', 8192), 8192);
  assert.equal(effectiveContextWindow('', null), null);
});

test('warns when the window is below the profile minimum', () => {
  assert.deepEqual(
    contextBelowProfileMinimum({ numCtx: '18000', profile: 'light', minByProfile: MIN }),
    { window: 18000, minimum: 32768 },
  );
  assert.deepEqual(
    contextBelowProfileMinimum({ numCtx: '', autoNumCtx: 8192, profile: 'full', minByProfile: MIN }),
    { window: 8192, minimum: 32768 },
  );
});

test('does not warn when the window fits, or when nothing is known', () => {
  assert.equal(contextBelowProfileMinimum({ numCtx: '8192', profile: 'tiny', minByProfile: MIN }), null);
  assert.equal(contextBelowProfileMinimum({ numCtx: '', autoNumCtx: null, profile: 'full', minByProfile: MIN }), null);
  assert.equal(contextBelowProfileMinimum({ numCtx: '1000', profile: 'tiny', minByProfile: {} }), null);
});
