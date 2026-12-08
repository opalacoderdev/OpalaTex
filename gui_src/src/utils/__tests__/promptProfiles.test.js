import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  DEFAULT_PROMPT_FEATURES,
  PROMPT_PROFILES,
  contextBelowProfileMinimum,
  defaultPromptFeatures,
  effectiveContextWindow,
  estimatedFeatureTokens,
  normalizePromptFeatures,
  normalizePromptProfile,
  profileMinimumContext,
} from '../promptProfiles.js';

// The shape the catalog endpoint sends as `prompt_features`.
const FEATURES = {
  profiles: ['detailed', 'concise'],
  default_profile: 'detailed',
  default_features: ['web', 'commands', 'latex', 'ask'],
  groups: [
    { id: 'web', tools: ['web_search'], tokens: 300, detailed_tokens: 1000, dynamic_tools: false },
    { id: 'read', tools: ['read_file'], tokens: 2350, detailed_tokens: 2900, dynamic_tools: false },
    { id: 'monitors', tools: ['register_monitor'], tokens: 2200, detailed_tokens: 2200, dynamic_tools: false },
  ],
  base_tokens: { detailed: 1600, concise: 150 },
  tool_contract_tokens: { detailed: 1600, concise: 1200 },
  min_context_floor: 4096,
  baseline_share: 0.75,
  context_ladder: [4096, 8192, 16384, 32768, 65536, 131072],
};

test('offers the two profiles in order, detailed by default', () => {
  assert.deepEqual(PROMPT_PROFILES, ['detailed', 'concise']);
  assert.equal(normalizePromptProfile('CONCISE'), 'concise');
  assert.equal(normalizePromptProfile(''), 'detailed');
  assert.equal(normalizePromptProfile('full'), 'detailed');
});

test('a new model starts with the backend default features', () => {
  assert.deepEqual(defaultPromptFeatures(FEATURES), ['web', 'commands', 'latex', 'ask']);
  assert.deepEqual(defaultPromptFeatures(null), DEFAULT_PROMPT_FEATURES);
});

test('keeps known features once, in the catalog order', () => {
  assert.deepEqual(normalizePromptFeatures(['read', 'WEB', 'read', 'bogus'], FEATURES), ['web', 'read']);
  assert.deepEqual(normalizePromptFeatures(null, FEATURES), []);
  assert.deepEqual(normalizePromptFeatures(['web'], null), []);
});

test('estimates the request like the backend, per profile', () => {
  assert.equal(estimatedFeatureTokens([], FEATURES, 'concise'), 150);
  assert.equal(estimatedFeatureTokens(['web'], FEATURES, 'concise'), 150 + 300 + 1200);
  assert.equal(estimatedFeatureTokens(['web'], FEATURES, 'detailed'), 1600 + 1000 + 1600);
  assert.equal(estimatedFeatureTokens(['web'], null, 'concise'), null);
});

test('the minimum grows with the selection and the profile', () => {
  const min = (profile, features) => profileMinimumContext({ profile, features, featureCatalog: FEATURES });
  assert.equal(min('concise', []), 4096);
  assert.equal(min('concise', ['web']), 4096);
  // 150 + 300 + 2350 + 2200 + 1200 = 6200 tokens; / 0.75 = 8267.
  assert.equal(min('concise', ['web', 'read', 'monitors']), 16384);
  // 1600 + 1000 + 2900 + 2200 + 1600 = 9300 tokens; / 0.75 = 12400.
  assert.equal(min('detailed', ['web', 'read', 'monitors']), 16384);
  assert.equal(min('detailed', ['web']), 8192);
  assert.equal(profileMinimumContext({ profile: 'concise', features: [], featureCatalog: null }), null);
});

test('warns from the selection minimum', () => {
  assert.deepEqual(
    contextBelowProfileMinimum({
      numCtx: '8192', profile: 'concise', features: ['web', 'read', 'monitors'], featureCatalog: FEATURES,
    }),
    { window: 8192, minimum: 16384 },
  );
  assert.deepEqual(
    contextBelowProfileMinimum({
      numCtx: '', autoNumCtx: 4096, profile: 'detailed', features: ['web'], featureCatalog: FEATURES,
    }),
    { window: 4096, minimum: 8192 },
  );
});

test('an explicit num_ctx wins over Auto', () => {
  assert.equal(effectiveContextWindow('18000', 8192), 18000);
  assert.equal(effectiveContextWindow('', 8192), 8192);
  assert.equal(effectiveContextWindow('', null), null);
});

test('does not warn when the window fits, or when nothing is known', () => {
  const args = { profile: 'concise', features: [], featureCatalog: FEATURES };
  assert.equal(contextBelowProfileMinimum({ ...args, numCtx: '4096' }), null);
  assert.equal(contextBelowProfileMinimum({ ...args, numCtx: '', autoNumCtx: null }), null);
  assert.equal(contextBelowProfileMinimum({ ...args, numCtx: '1000', featureCatalog: null }), null);
});
