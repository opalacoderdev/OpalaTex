import test from 'node:test';
import assert from 'node:assert/strict';

import {
  catalogReasoning,
  chatReasoningEffort,
  normalizeChatReasoningEffort,
  offeredReasoningEfforts,
  withChatReasoningEffort,
} from '../chatReasoningEffort.js';

const CHATS = [
  { id: 'main_proj', name: 'Main Chat', reasoning_effort: '' },
  { id: 'c2', name: 'Review', reasoning_effort: 'low' },
  // A chat added locally before the list was refetched carries no field.
  { id: 'c3', name: 'Fresh' },
];

test('each chat reports its own effort and none means follow the catalog', () => {
  assert.equal(chatReasoningEffort(CHATS, 'c2'), 'low');
  assert.equal(chatReasoningEffort(CHATS, 'main_proj'), '');
  assert.equal(chatReasoningEffort(CHATS, 'c3'), '');
  assert.equal(chatReasoningEffort(CHATS, 'missing'), '');
  assert.equal(chatReasoningEffort(undefined, 'c2'), '');
});

test('a value no level names is not an override', () => {
  assert.equal(normalizeChatReasoningEffort(' HIGH '), 'high');
  assert.equal(normalizeChatReasoningEffort('none'), '');
  assert.equal(normalizeChatReasoningEffort('max'), 'max');
  assert.equal(normalizeChatReasoningEffort('extreme'), '');
  assert.equal(normalizeChatReasoningEffort(null), '');
});

test('setting an effort touches only the chat it was set on', () => {
  const next = withChatReasoningEffort(CHATS, 'c3', 'high');
  assert.equal(chatReasoningEffort(next, 'c3'), 'high');
  assert.equal(chatReasoningEffort(next, 'c2'), 'low');
  assert.equal(next[0], CHATS[0]);
  assert.equal(chatReasoningEffort(CHATS, 'c3'), '');

  const cleared = withChatReasoningEffort(next, 'c2', '');
  assert.equal(chatReasoningEffort(cleared, 'c2'), '');
});

test('the catalog decides whether a model has an effort to change', () => {
  const models = [
    { id: 'ollama/glm:cloud', supports_thinking: true, reasoning_effort: 'high' },
    { id: 'openai/plain', supports_thinking: false, reasoning_effort: null },
  ];
  assert.deepEqual(catalogReasoning(models, 'ollama/glm:cloud'), { supportsThinking: true, effort: 'high', supportedEfforts: [] });
  assert.deepEqual(catalogReasoning(models, 'openai/plain'), { supportsThinking: false, effort: '', supportedEfforts: [] });
  assert.deepEqual(catalogReasoning(models, 'not/in-catalog'), { supportsThinking: false, effort: '', supportedEfforts: [] });
});

test('only the levels every reasoning model of the chat accepts are offered', () => {
  const models = [
    { id: 'openai/glm-5.4', supports_thinking: true, supported_reasoning_efforts: ['low', 'high', 'max'] },
    { id: 'openai/gpt', supports_thinking: true, supported_reasoning_efforts: ['low', 'medium', 'high'] },
    { id: 'ollama/free', supports_thinking: true },
    { id: 'openai/plain', supports_thinking: false, supported_reasoning_efforts: ['high'] },
  ];
  const glm = catalogReasoning(models, 'openai/glm-5.4');
  assert.deepEqual(glm.supportedEfforts, ['low', 'high', 'max']);
  // Undeclared everywhere: the default levels, without max.
  assert.deepEqual(offeredReasoningEfforts([catalogReasoning(models, 'ollama/free')]), ['low', 'medium', 'high', 'xhigh']);
  // One declared list narrows the choice; an undeclared worker does not.
  assert.deepEqual(offeredReasoningEfforts([glm, catalogReasoning(models, 'ollama/free')]), ['low', 'high', 'max']);
  // Two declared lists: only the common levels.
  assert.deepEqual(offeredReasoningEfforts([glm, catalogReasoning(models, 'openai/gpt')]), ['low', 'high']);
  // A model that does not reason receives no effort, so its list does not count.
  assert.deepEqual(offeredReasoningEfforts([catalogReasoning(models, 'openai/plain'), glm]), ['low', 'high', 'max']);
});
