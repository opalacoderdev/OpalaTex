import test from 'node:test';
import assert from 'node:assert/strict';
import {
  EMPTY_RESPONSE_NUDGE, OLLAMA_TOOL_CALL_JSON_ALERT, TEXT_TOOL_CALL_NUDGE, isOllamaToolCallJsonError, runAgentTurn,
} from '../loop.js';
import { hasTextToolCall } from '../textCalls.js';
import { AgentLimitError, ProviderError, providerErrorHint } from '../errors.js';
import {
  OPENCODE_SESSION_HEADER, PROVIDER_PRESETS, conversationSessionId, createCompletion, isOpenCodeEndpoint, parseModelId, resolveChoice,
} from '../providers.js';
import { openAiChunks, sseTransport } from './helpers.js';

const TOOLS = [
  { name: 'read_file', description: '', parameters: { type: 'object', properties: { path: { type: 'string' }, start_line: { type: 'integer' } }, required: ['path'] } },
  { name: 'list_files', description: '', parameters: { type: 'object', properties: { path: { type: 'string' } } } },
];

// ── Tool calls written as text ──────────────────────────────────────────────

test('a tool call written as JSON, markup or bare arguments is recognized', () => {
  assert.ok(hasTextToolCall('{"name": "read_file", "arguments": {"path": "a.tex"}}', TOOLS));
  assert.ok(hasTextToolCall('I will read it. {"function": {"name": "read_file"}}', TOOLS));
  assert.ok(hasTextToolCall('<tool_call>{"name":"read_file"}</tool_call>', TOOLS));
  assert.ok(hasTextToolCall('<function=read_file>\n<parameter=path>a.tex</parameter>', TOOLS), 'unterminated markup');
  assert.ok(hasTextToolCall('Reading: {"path": "main.tex", "start_line": 3}', TOOLS), 'arguments of a tool with a required key');
  assert.ok(hasTextToolCall('{"path": "chapters"}', TOOLS), 'the whole answer is an optional-only tool\'s arguments');
});

test('JSON the model shows, and ordinary data, is not a tool call', () => {
  assert.ok(!hasTextToolCall('Example:\n```json\n{"name": "read_file", "arguments": {}}\n```', TOOLS));
  assert.ok(!hasTextToolCall('The config is {"name": "thesis", "version": 2}.', TOOLS));
  assert.ok(!hasTextToolCall('Use {"path": "x"} in your settings file, then rebuild.', [TOOLS[1]]), 'optional-only fits only a whole answer');
  assert.ok(!hasTextToolCall('Plain answer with math $\\{x\\}$.', TOOLS));
});

function scripted(replies) {
  const seen = [];
  const complete = async (request) => {
    seen.push(request.messages.map((message) => ({ ...message })));
    const next = replies.shift();
    if (next instanceof Error) throw next;
    return { content: '', reasoning: '', toolCalls: [], ...next };
  };
  complete.seen = seen;
  return complete;
}

test('a call written as text is not delivered: the model is told, and its real call runs', async () => {
  const events = [];
  const complete = scripted([
    { content: '{"name": "list_files", "arguments": {}}' },
    { toolCalls: [{ id: 'c1', name: 'list_files', arguments: '{}' }] },
    { content: 'Two files.' },
  ]);
  const tools = [{ ...TOOLS[1], run: async () => 'a.tex\nb.tex' }];
  const result = await runAgentTurn({ complete, messages: [{ role: 'user', content: 'q' }], tools, approve: async () => true, onEvent: (event) => events.push(event.type) });
  assert.equal(result.content, 'Two files.');
  assert.ok(events.includes('retract'));
  const second = complete.seen[1];
  assert.deepEqual(second.slice(-2), [{ role: 'assistant', content: '{"name": "list_files", "arguments": {}}' }, { role: 'system', content: TEXT_TOOL_CALL_NUDGE }]);
});

test('a model that keeps writing calls as text ends the turn with that reason', async () => {
  const text = { content: '<tool_call>{"name":"list_files"}</tool_call>' };
  const complete = scripted([text, text, text]);
  await assert.rejects(
    runAgentTurn({ complete, messages: [], tools: TOOLS, approve: async () => true }),
    (error) => error instanceof AgentLimitError && /writing tool calls as text/.test(error.message),
  );
  assert.equal(complete.seen.length, 3);
});

// ── Empty answers ───────────────────────────────────────────────────────────

test('an empty answer is dropped and the model asked for one', async () => {
  const complete = scripted([{ content: '  ' }, { content: 'Here it is.' }]);
  const result = await runAgentTurn({ complete, messages: [{ role: 'user', content: 'q' }], tools: TOOLS, approve: async () => true });
  assert.equal(result.content, 'Here it is.');
  assert.deepEqual(complete.seen[1], [{ role: 'user', content: 'q' }, { role: 'system', content: EMPTY_RESPONSE_NUDGE }]);
});

test('an answer that stays empty fails the turn instead of storing nothing', async () => {
  const complete = scripted([{}, {}, {}]);
  await assert.rejects(runAgentTurn({ complete, messages: [], tools: TOOLS, approve: async () => true }), /answered with nothing, 3 times/);
});

// ── Ollama's tool-call JSON errors ──────────────────────────────────────────

test("Ollama's refusal of the model's tool-call JSON is answered with the desktop's alert", async () => {
  const refusal = new ProviderError('The model provider answered HTTP 500: error parsing tool call: raw=\'{"path": "a\nb"}\'');
  assert.ok(isOllamaToolCallJsonError(refusal));
  assert.ok(!isOllamaToolCallJsonError(new ProviderError('The model provider answered HTTP 500: overloaded')));
  const complete = scripted([refusal, { content: 'Done.' }]);
  const result = await runAgentTurn({ complete, messages: [{ role: 'user', content: 'q' }], tools: TOOLS, approve: async () => true });
  assert.equal(result.content, 'Done.');
  assert.deepEqual(complete.seen[1].at(-1), { role: 'system', content: OLLAMA_TOOL_CALL_JSON_ALERT });
  assert.match(OLLAMA_TOOL_CALL_JSON_ALERT, /write a line break as \\n and a backslash as \\\\, never/);
});

test('other provider errors are not retried', async () => {
  const complete = scripted([new ProviderError('HTTP 401: bad key')]);
  await assert.rejects(runAgentTurn({ complete, messages: [], tools: TOOLS, approve: async () => true }), /bad key/);
  assert.equal(complete.seen.length, 1);
});

// ── Provider diagnostics ────────────────────────────────────────────────────

test('errors whose text misleads get the desktop explanation', () => {
  assert.match(providerErrorHint('System message must be at the beginning.'), /accepts one system message/);
  assert.match(
    providerErrorHint('prompt is too long: 13557 tokens > 8221 maximum (prompt + generation)'),
    /caps a request at 8221 tokens .* needs 13557/,
  );
  assert.equal(providerErrorHint('rate limited'), '');
});

// ── OpenCode Go ─────────────────────────────────────────────────────────────

test('OpenCode gateways are recognized by connection or host, and nothing else', () => {
  assert.ok(isOpenCodeEndpoint({ provider: 'opencode', baseUrl: 'https://opencode.ai/zen/go/v1' }));
  assert.ok(isOpenCodeEndpoint({ provider: 'custom', baseUrl: 'https://opencode.ai/zen/go/v1' }));
  assert.ok(isOpenCodeEndpoint({ provider: 'openai', baseUrl: 'https://api.opencode.ai/v1' }));
  assert.ok(!isOpenCodeEndpoint({ provider: 'openai', baseUrl: 'https://api.openai.com/v1' }));
  assert.ok(!isOpenCodeEndpoint({ provider: 'custom', baseUrl: 'https://notopencode.ai.example.com/v1' }));
  assert.equal(PROVIDER_PRESETS.opencode.baseUrl, 'https://opencode.ai/zen/go/v1');
  assert.equal(parseModelId('opencode_go/kimi-k2').provider, 'opencode');
});

test('every request to OpenCode carries one session id per chat, the desktop\'s form', async () => {
  const transport = sseTransport([openAiChunks({ content: 'a' }), openAiChunks({ content: 'b' }), openAiChunks({ content: 'c' })]);
  const resolved = resolveChoice({ connectionId: 'c1', model: 'kimi-k2' }, [{ id: 'c1', provider: 'opencode', baseUrl: '', models: [] }]);
  let chatId = 'chat-1';
  const complete = createCompletion({ resolved, apiKey: 'k', transport, conversation: () => ({ scope: 'root-1', chatId }) });
  await complete({ messages: [{ role: 'user', content: 'q' }] });
  await complete({ messages: [{ role: 'user', content: 'q' }] });
  chatId = 'chat-2';
  await complete({ messages: [{ role: 'user', content: 'q' }] });
  const ids = transport.requests.map((request) => request.headers[OPENCODE_SESSION_HEADER]);
  assert.match(ids[0], /^ses_opalatex_[0-9a-f]{32}$/);
  assert.equal(ids[0], ids[1]);
  assert.notEqual(ids[0], ids[2]);
  assert.equal(ids[0], await conversationSessionId('root-1', 'chat-1'));
  assert.equal(transport.requests[0].url, 'https://opencode.ai/zen/go/v1/chat/completions');
});

test('the session header is never sent to other providers', async () => {
  const transport = sseTransport([openAiChunks({ content: 'a' })]);
  const resolved = resolveChoice({ connectionId: 'c1', model: 'gpt' }, [{ id: 'c1', provider: 'openai', baseUrl: '', models: [] }]);
  await createCompletion({ resolved, apiKey: 'k', transport, conversation: () => ({ scope: 'r', chatId: 'c' }) })({ messages: [] });
  assert.equal(transport.requests[0].headers[OPENCODE_SESSION_HEADER], undefined);
});
