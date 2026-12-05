import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  PROMPT_PROFILES,
  contextBelowProfileMinimum,
  effectiveContextWindow,
  estimatedFeatureTokens,
  normalizePromptFeatures,
  normalizePromptProfile,
  profileMinimumContext,
} from '../promptProfiles.js';

const MIN = { full: 32768, light: 32768, tiny: 8192, alacarte: 4096 };

// The shape the catalog endpoint sends as `prompt_features`.
const FEATURES = {
  groups: [
    { id: 'web', tools: ['web_search'], tokens: 250, dynamic_tools: false },
    { id: 'read', tools: ['read_file'], tokens: 2250, dynamic_tools: false },
    { id: 'monitors', tools: ['register_monitor'], tokens: 2150, dynamic_tools: false },
  ],
  base_tokens: 150,
  tool_contract_tokens: 900,
  baseline_share: 0.75,
  context_ladder: [4096, 8192, 16384, 32768, 65536, 131072],
};

test('offers the four profiles in order', () => {
  assert.deepEqual(PROMPT_PROFILES, ['full', 'light', 'tiny', 'alacarte']);
});

test('keeps known features once, in the catalog order', () => {
  assert.deepEqual(normalizePromptFeatures(['read', 'WEB', 'read', 'bogus'], FEATURES), ['web', 'read']);
  assert.deepEqual(normalizePromptFeatures(null, FEATURES), []);
  assert.deepEqual(normalizePromptFeatures(['web'], null), []);
});

test('estimates the alacarte request like the backend', () => {
  assert.equal(estimatedFeatureTokens([], FEATURES), 150);
  assert.equal(estimatedFeatureTokens(['web'], FEATURES), 150 + 250 + 900);
  assert.equal(estimatedFeatureTokens(['web'], null), null);
});

test('the alacarte minimum grows with the selection', () => {
  const min = features => profileMinimumContext({
    profile: 'alacarte', features, minByProfile: MIN, featureCatalog: FEATURES,
  });
  assert.equal(min([]), 4096);
  assert.equal(min(['web']), 4096);
  // 150 + 250 + 2250 + 2150 + 900 = 5700 tokens; / 0.75 = 7600.
  assert.equal(min(['web', 'read', 'monitors']), 8192);
  assert.equal(profileMinimumContext({ profile: 'tiny', minByProfile: MIN, featureCatalog: FEATURES }), 8192);
});

test('warns from the alacarte selection minimum', () => {
  assert.deepEqual(
    contextBelowProfileMinimum({
      numCtx: '4096', profile: 'alacarte', minByProfile: MIN,
      features: ['web', 'read', 'monitors'], featureCatalog: FEATURES,
    }),
    { window: 4096, minimum: 8192 },
  );
  assert.equal(
    contextBelowProfileMinimum({
      numCtx: '4096', profile: 'alacarte', minByProfile: MIN, features: [], featureCatalog: FEATURES,
    }),
    null,
  );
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
